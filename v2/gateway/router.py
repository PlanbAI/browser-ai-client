import asyncio
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from .errors import GatewayError

class Routing(BaseModel):
    model_config = ConfigDict(extra='forbid')
    strategy: Literal['fixed', 'first_available', 'fallback', 'priority']
    order: list[str] | None = Field(default=None, max_length=50)
    skip_busy: bool = False
    require_capabilities: list[Literal['images', 'files']] | None = Field(default=None, max_length=2)

class Router:
    def __init__(self, slots, settings):
        self.slots, self.settings = slots, settings
        self.changed = asyncio.Event()
        self.waiters = 0
        for slot in slots.values():
            slot.notify = self.notify
        for order in (settings.default_order, settings.fallback_order):
            if len(set(order)) != len(order) or set(order) - slots.keys():
                raise RuntimeError('Invalid configured routing order')
        if settings.default_strategy not in {'first_available', 'priority'}:
            raise RuntimeError('Invalid configured default strategy')

    def notify(self):
        self.changed.set()

    def plan(self, model, route, required_capabilities=()):
        if route is None:
            route = Routing(strategy='fixed' if model != 'auto' else self.settings.default_strategy)
        strategy = route.strategy
        if model == 'auto' and strategy in {'fixed', 'fallback'}:
            raise GatewayError('invalid_routing', 'Automatic model requires an automatic strategy', 400, submission='not_submitted')
        if model != 'auto' and strategy in {'first_available', 'priority'}:
            raise GatewayError('invalid_routing', 'Automatic strategy requires model=auto', 400, submission='not_submitted')
        if model != 'auto' and model not in self.slots:
            raise GatewayError('model_not_found', 'Model is not enabled', 404, submission='not_submitted')
        if strategy == 'fixed':
            if route.order is not None or route.skip_busy:
                raise GatewayError('invalid_routing', 'Fixed routing cannot use order or skip_busy', 400, submission='not_submitted')
            if not set(required_capabilities).issubset(getattr(self.slots[model].adapter, 'capabilities', ())):
                raise GatewayError('unsupported_capability', 'Selected provider does not declare the required capabilities', 400, submission='not_submitted')
            return route, [model]
        if strategy == 'fallback':
            order = list(route.order if route.order is not None else self.settings.fallback_order)
            if model in order or not order:
                raise GatewayError('invalid_routing', 'Fallback requires distinct explicit alternatives', 400, submission='not_submitted')
            order.insert(0, model)
        elif strategy == 'priority':
            order = list(route.order if route.order is not None else self.settings.default_order)
        else:
            order = list(route.order if route.order is not None else self.settings.default_order or self.slots)
        if not order and route.strategy == 'first_available' and route.order is None:
            raise GatewayError('no_available_provider', 'No enabled providers', submission='not_submitted')
        if strategy == 'first_available' and route.skip_busy:
            raise GatewayError('invalid_routing', 'First available already skips busy providers', 400, submission='not_submitted')
        if not order or len(set(order)) != len(order) or set(order) - self.slots.keys():
            raise GatewayError('invalid_routing', 'Order must contain distinct enabled models', 400, submission='not_submitted')
        unsupported = [key for key in order if not set(required_capabilities).issubset(
            getattr(self.slots[key].adapter, 'capabilities', ()))]
        if unsupported:
            order = [key for key in order if key not in unsupported]
        if not order:
            manual_key = 'manual-web'
            if (strategy != 'fixed' and self.settings.enable_manual_fallback
                    and manual_key in self.slots
                    and set(required_capabilities).issubset(
                        getattr(self.slots[manual_key].adapter, 'capabilities', ()))):
                return route, [manual_key]
            raise GatewayError('unsupported_capability', 'No routing candidate supports the required capabilities', 400, submission='not_submitted')
        return route, order

    async def ask(self, model, route, prompt, request_id, attachments=()):
        meta = {'strategy': route.strategy if route is not None else ('fixed' if model != 'auto' else self.settings.default_strategy),
                'request_id': request_id, 'attempts': [], 'selected': None}
        required = set(getattr(route, 'require_capabilities', None) or ())
        required.update(kind for kind, _ in attachments)
        try:
            route, order = self.plan(model, route, required)
        except GatewayError as exc:
            exc.routing = meta
            raise
        meta['strategy'] = route.strategy
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.queue_timeout
        execution_budget = max(
            [self.settings.response_timeout + 90]
            + [getattr(self.slots[key].adapter, 'timeout', 0) for key in order]
        )
        total_deadline = deadline + execution_budget
        remaining = list(order)
        def fail(exc):
            exc.routing = meta
            return exc
        if self.waiters >= max(1, len(self.slots)) * (self.settings.max_pending + 1):
            raise fail(GatewayError('queue_full', 'Router queue full', 429, submission='not_submitted'))
        self.waiters += 1
        try:
            while remaining:
                self.changed.clear()
                if route.strategy == 'fixed':
                    eligible = remaining
                else:
                    eligible = [k for k in remaining if self.slots[k].eligible()
                                and not required.intersection(self.slots[k].limited_capabilities())]
                    for key in list(remaining):
                        if key not in eligible:
                            meta['attempts'].append({'model': key, 'code': 'provider_unavailable', 'submission': 'not_submitted'})
                            remaining.remove(key)
                if not eligible:
                    manual_key = 'manual-web'
                    if (route.strategy != 'fixed' and self.settings.enable_manual_fallback
                            and manual_key in self.slots and manual_key not in remaining
                            and not any(item['model'] == manual_key for item in meta['attempts'])):
                        remaining.append(manual_key)
                        continue
                    raise fail(GatewayError('no_available_provider', 'No eligible provider', submission='not_submitted'))
                if route.strategy == 'first_available' or route.skip_busy:
                    choices = [k for k in eligible if self.slots[k].available()]
                    if not choices:
                        left = deadline - loop.time()
                        if left <= 0:
                            raise fail(GatewayError('queue_timeout', 'No free provider before deadline', submission='not_submitted'))
                        try:
                            # Periodic wake-up also handles freshness expiry.
                            await asyncio.wait_for(self.changed.wait(), min(left, 1))
                        except TimeoutError:
                            pass
                        continue
                    key = choices[0]
                else:
                    key = eligible[0]
                if loop.time() >= deadline:
                    raise fail(GatewayError('queue_timeout', 'Routing deadline reached', submission='not_submitted'))
                # No await between selection and slot reservation; ask increments pending synchronously.
                meta['selected'] = key
                remaining.remove(key)
                try:
                    answer = await self.slots[key].ask(prompt, deadline=deadline, total_deadline=total_deadline,
                                                       attachments=attachments, required_capabilities=required)
                except GatewayError as exc:
                    meta['attempts'].append({'model': key, 'code': exc.code, 'submission': exc.submission})
                    manual_fallback = (
                        self.settings.enable_manual_fallback
                        and key != 'manual-web'
                        and 'manual-web' in self.slots
                        and exc.submission == 'not_submitted'
                    )
                    if manual_fallback and 'manual-web' not in remaining:
                        remaining.append('manual-web')
                    if (route.strategy == 'fixed' and not manual_fallback) or exc.submission != 'not_submitted' or not remaining:
                        raise fail(exc)
                    continue
                meta['attempts'].append({'model': key, 'code': 'ok', 'submission': 'completed'})
                return key, answer, meta
            raise fail(GatewayError('no_available_provider', 'No candidate remains', submission='not_submitted'))
        finally:
            self.waiters -= 1
