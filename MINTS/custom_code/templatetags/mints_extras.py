import logging
from datetime import datetime, timedelta

from django import template
from django.conf import settings
from django.urls import reverse

import plotly.graph_objs as go
from plotly import offline

from custom_code.cutouts import get_field_cutout
from tom_observations.facilities.lco import (
    LCOPhotometricSequenceForm,
    LCOSpectroscopicSequenceForm,
)
from tom_observations.utils import get_sidereal_visibility

logger = logging.getLogger(__name__)

register = template.Library()


@register.inclusion_tag('custom_code/partials/field_cutout.html')
def field_cutout(target):
    """
    Renders a field-cutout image panel for a target: DES by default,
    falling back to PS1 (3PI) or DSS depending on declination / availability.
    """
    if target.type != 'SIDEREAL':
        return {'target': target, 'cutout': None}
    cutout = get_field_cutout(target.ra, target.dec, size_arcmin=3.0)
    return {'target': target, 'cutout': cutout}


@register.inclusion_tag('custom_code/partials/target_names.html')
def target_names(target):
    """
    Renders the target's primary name plus all known aliases (ZTF, ATLAS,
    etc.), each with a little badge indicating the survey it's from where
    recognizable.
    """
    aliases = list(target.aliases.all()) if hasattr(target, 'aliases') else []
    return {'target': target, 'aliases': aliases}


def _survey_badge(name):
    name_upper = name.upper()
    if name_upper.startswith('ZTF'):
        return 'ZTF'
    if name_upper.startswith('AT') or name_upper.startswith('SN'):
        return 'TNS'
    if name_upper.startswith('ATLAS'):
        return 'ATLAS'
    if name_upper.startswith('GAIA'):
        return 'Gaia'
    return None


register.filter('survey_badge', _survey_badge)


# Default exposure time (seconds), exposure count, and block number for the
# filters we want *on* by default in the photometry quick-trigger. Filters
# not listed here are left completely blank (not even a 0), so
# LCOPhotometricSequenceForm's FilterField.clean() treats them as empty and
# _build_instrument_configs() skips them entirely -- submitting an explicit
# 0-second exposure_time gets rejected by LCO's API ("must be greater than
# 0"), so "I don't want this filter" has to mean "leave it blank", not "set
# it to zero". Each of these filters is still shown in the form (unfilled),
# so the user can turn any of them on/off or edit values before submitting.
PHOTOMETRY_FILTER_DEFAULTS = {
    # filter_code: (exposure_time, exposure_count, block_num)
    'U': (300, 2, 1),
    'B': (200, 2, 1),
    'V': (120, 2, 1),
    'gp': (200, 2, 1),
    'rp': (120, 2, 1),
    'ip': (120, 2, 1),
}


def build_trigger_panel_context(target):
    """
    Builds the context dict for the "Trigger Observation" panel (photometry +
    spectroscopy quick-trigger forms for LCO). Shared by the `quick_trigger_panel`
    inclusion tag and the `TriggerPanelPartialView` (used to lazy-load this panel
    via HTMX so it doesn't block the rest of the target detail page behind a
    synchronous LCO API call for instruments/proposals).
    """
    proposal_code = getattr(settings, 'MINTS_LCO_PROPOSAL_CODE', '')

    phot_initial = {
        'target_id': target.id,
        'facility': 'LCO',
        'observation_type': 'PHOTOMETRIC_SEQUENCE',
        'name': target.name,
        'proposal': proposal_code,
        'cadence_strategy': 'ResumeCadenceAfterFailureStrategy',  # "Repeating every"
        'cadence_frequency': 72,  # hours (3 days, to match "Repeating every 3.0 Days")
        'max_airmass': 1.6,
        'min_lunar_distance': 20,
        'ipp_value': 1.0,
        'observation_mode': 'NORMAL',
    }
    for filter_code, (exp_time, exp_count, block_num) in PHOTOMETRY_FILTER_DEFAULTS.items():
        phot_initial[f'{filter_code}_0'] = exp_time
        phot_initial[f'{filter_code}_1'] = exp_count
        phot_initial[f'{filter_code}_2'] = block_num
    spec_initial = {
        'target_id': target.id,
        'facility': 'LCO',
        'observation_type': 'SPECTROSCOPIC_SEQUENCE',
        'proposal': proposal_code,
        'max_airmass': 2.0,
        'min_lunar_distance': 30,
        'ipp_value': 1.05,
        'observation_mode': 'NORMAL',
        'exposure_time': 1800,
        'exposure_count': 1,
        'cadence_frequency': 72,
        'site': 'any',
        'guider_mode': 'on',
        'guider_exposure_time': 30,
    }

    api_key = settings.FACILITIES.get('LCO', {}).get('api_key', '')

    result = {
        'target': target,
        'photometry_form': None,
        'spectroscopy_form': None,
        'proposal_code': proposal_code,
        'proposal_is_placeholder': (not proposal_code) or ('PLACEHOLDER' in proposal_code),
        'api_key_missing': not api_key,
        'trigger_error': None,
    }

    # Building these forms calls out to the LCO API (to fetch instruments and
    # your proposal list), so network issues or a missing/bad API key can
    # raise here. Fail loudly-but-gracefully with a message in the panel
    # instead of silently blanking the whole tab or crashing the page.
    try:
        photometry_form = LCOPhotometricSequenceForm(initial=phot_initial)
        spectroscopy_form = LCOSpectroscopicSequenceForm(initial=spec_initial)
        photometry_form.helper.form_action = reverse('tom_observations:create', kwargs={'facility': 'LCO'})
        spectroscopy_form.helper.form_action = reverse('tom_observations:create', kwargs={'facility': 'LCO'})
        result['photometry_form'] = photometry_form
        result['spectroscopy_form'] = spectroscopy_form
    except Exception as e:
        logger.exception('Failed to build LCO quick-trigger forms for target %s', target.name)
        result['trigger_error'] = str(e)

    return result


@register.inclusion_tag('custom_code/partials/quick_trigger.html', takes_context=True)
def quick_trigger_panel(context, target):
    """
    Renders a simplified "Trigger Observation" panel for photometry and
    spectroscopy on LCO, using the SNEx-style sequence forms that already
    ship with TOM Toolkit, pre-filled with the MINTS proposal code.
    """
    return build_trigger_panel_context(target)


# UT Austin's own LCO site (McDonald Observatory) -- highlighted on visibility
# plots so it's easy to spot at a glance.
MINTS_HIGHLIGHT_SITE = 'McDonald'
MINTS_HIGHLIGHT_COLOR = '#BF5700'  # UT Austin burnt orange


@register.inclusion_tag('custom_code/partials/visibility_plot.html')
def mints_visibility_plot(target, length_hours=24, interval_minutes=10, airmass_limit=2.5):
    """
    Renders a visibility/airmass plot for the target across all major LCO
    sites (Siding Spring, Sutherland, Teide, Cerro Tololo, McDonald,
    Haleakala), for the next `length_hours` hours starting now. McDonald
    Observatory -- UT Austin's own LCO site -- is bolded in the legend and
    drawn with a thicker, distinctly-colored line so it stands out.

    Unlike the stock `target_plan` tag, this always renders a plot
    immediately (no need to submit a date-range form first).
    """
    if target.type != 'SIDEREAL':
        return {'target': target, 'visibility_graph': None}

    start_time = datetime.utcnow()
    end_time = start_time + timedelta(hours=length_hours)

    try:
        visibility_data = get_sidereal_visibility(
            target, start_time, end_time, interval_minutes, airmass_limit
        )
    except Exception:
        logger.exception('Failed to compute visibility for target %s', target.name)
        return {'target': target, 'visibility_graph': None}

    plot_data = []
    for site, data in visibility_data.items():
        # Site keys look like "(LCO) McDonald" -- match on the site name at the end.
        is_highlight = site.split(') ', 1)[-1] == MINTS_HIGHLIGHT_SITE
        plot_data.append(go.Scatter(
            x=data[0],
            y=data[1],
            mode='lines',
            name=f'<b>{site}</b>' if is_highlight else site,
            line=dict(
                width=4 if is_highlight else 2,
                color=MINTS_HIGHLIGHT_COLOR if is_highlight else None,
            ),
        ))

    layout = go.Layout(
        yaxis=dict(autorange='reversed', title='Airmass'),
        xaxis=dict(title='Time (UTC)'),
        height=400,
        margin=dict(t=10, b=40),
        legend=dict(orientation='v'),
    )
    fig = go.Figure(data=plot_data, layout=layout)
    visibility_graph = offline.plot(fig, output_type='div', show_link=False)

    return {'target': target, 'visibility_graph': visibility_graph}
