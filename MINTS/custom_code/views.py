import logging

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect, render, get_object_or_404
from django.urls import reverse
from django.views.generic import FormView
from django.views.generic.base import View
from django.http import JsonResponse
from django.core.cache import cache

from .forms import QuickAddTargetForm
from .quicklookup import resolve_and_create_target, LookupError_
from .cutouts import get_field_cutout
from .templatetags.mints_extras import build_trigger_panel_context

logger = logging.getLogger(__name__)


class QuickAddTargetView(LoginRequiredMixin, FormView):
    """
    "Add Object" page: user pastes a TNS or ZTF name, MINTS resolves it via
    TNS/ALeRCE and creates the Target, then redirects to the target detail
    page.
    """
    template_name = 'custom_code/quick_add_target.html'
    form_class = QuickAddTargetForm

    def form_valid(self, form):
        raw_name = form.cleaned_data['name']
        try:
            target = resolve_and_create_target(raw_name, user=self.request.user, request=self.request)
        except LookupError_ as e:
            messages.error(self.request, str(e))
            return self.render_to_response(self.get_context_data(form=form))
        except Exception:
            logger.exception('Unexpected error resolving target %s', raw_name)
            messages.error(
                self.request,
                f'Something went wrong looking up "{raw_name}". Please check the name and try again, '
                'or add the target manually.'
            )
            return self.render_to_response(self.get_context_data(form=form))

        messages.success(self.request, f'Added target {target.name}.')
        return redirect(reverse('tom_targets:detail', kwargs={'pk': target.id}))


class FieldCutoutView(View):
    """
    Returns (and caches) a field cutout image for a target: DES DR2 by
    default, falling back to Pan-STARRS1 (3PI) if the field isn't in the DES
    footprint, and to DSS as a last resort.
    """

    def get(self, request, pk):
        size = float(request.GET.get('size', 3.0))  # arcmin
        cache_key = f'mints_cutout_{pk}_{size}'
        cached = cache.get(cache_key)
        if cached:
            return JsonResponse(cached)

        from tom_targets.models import Target
        try:
            target = Target.objects.get(pk=pk)
        except Target.DoesNotExist:
            return JsonResponse({'error': 'Target not found'}, status=404)

        result = get_field_cutout(target.ra, target.dec, size_arcmin=size)
        cache.set(cache_key, result, 3600 * 6)
        return JsonResponse(result)


class TriggerPanelPartialView(View):
    """
    Renders just the "Trigger Observation" panel (quick_trigger.html) for a
    target. Building this panel calls out to the LCO API (to fetch the
    instrument list and your proposal list), which can be slow or hiccup on
    a cold cache -- rendering it as part of the full target-detail page load
    made the whole page feel like it "didn't load properly" until the LCO
    API responses were warm/cached. Instead, the target detail page now
    lazy-loads this panel via HTMX only once the Trigger Observation tab is
    actually shown, so the rest of the page is never blocked on it, and
    switching to the tab always triggers a fresh, self-contained fetch.
    """

    def get(self, request, pk):
        from tom_targets.models import Target
        target = get_object_or_404(Target, pk=pk)
        context = build_trigger_panel_context(target)
        return render(request, 'custom_code/partials/quick_trigger.html', context)
