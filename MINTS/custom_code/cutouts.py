"""
MINTS field cutout service.

Returns a cutout image URL for a target field, preferring DES imagery
(served via the DESI Legacy Imaging Surveys DR10 cutout service, which
mosaics in the full 6-year Dark Energy Survey DECam data for the southern
sky: https://www.legacysurvey.org/dr10/description/#obtaining-images-and-raw-data),
and falling back to Pan-STARRS1 (3PI) for fields outside the DES/DECam
footprint (Dec too far north), and finally to DSS as a last resort.

No API key is required for either service, so this works out of the box.
"""
import logging

import requests

logger = logging.getLogger(__name__)

LEGACY_SURVEY_JPEG_URL = 'https://www.legacysurvey.org/viewer/jpeg-cutout'
PS1_FILENAMES_URL = 'https://ps1images.stsci.edu/cgi-bin/ps1filenames.py'
PS1_CUTOUT_URL = 'https://ps1images.stsci.edu/cgi-bin/fitscut.cgi'
DSS_CUTOUT_URL = 'https://archive.stsci.edu/cgi-bin/dss_search'

# The Legacy Survey DR10 "south" layer is built almost entirely from DES
# (Dark Energy Survey) DECam imaging south of Dec ~= 32.375 deg, which is
# effectively the whole DES footprint (Dec below about +5, in practice).
# Above that we fall back to Pan-STARRS1 (3PI), which covers Dec > -30.
DES_DEC_LIMIT = 32.375
PS1_DEC_LIMIT = -30.0

DEFAULT_PIXSCALE = 0.262  # arcsec/pix, native Legacy Survey resolution
DEFAULT_SIZE_PIX = 300


def _legacy_survey_url(ra, dec, size_arcmin=3.0, layer='ls-dr10'):
    pixscale = DEFAULT_PIXSCALE
    size_pix = min(512, max(64, int((size_arcmin * 60) / pixscale)))
    return (
        f'{LEGACY_SURVEY_JPEG_URL}?ra={ra}&dec={dec}&layer={layer}'
        f'&pixscale={pixscale}&size={size_pix}'
    )


def _ps1_url(ra, dec, size_arcmin=3.0):
    """Build a PS1 color cutout URL. Requires a lookup of available filenames first."""
    size_pix = min(1600, max(64, int((size_arcmin * 60) / 0.25)))
    try:
        resp = requests.get(
            PS1_FILENAMES_URL,
            params={'ra': ra, 'dec': dec, 'filters': 'grizy'},
            timeout=10,
        )
        resp.raise_for_status()
        lines = [line for line in resp.text.splitlines() if line.strip()]
        if len(lines) < 2:
            return None
        header = lines[0].split()
        rows = [line.split() for line in lines[1:]]
        filter_idx = header.index('filter')
        filename_idx = header.index('filename')
        by_filter = {row[filter_idx]: row[filename_idx] for row in rows}
        # Prefer red-to-blue ordering for a 3-color composite: y/z, i/r, g
        red = by_filter.get('y') or by_filter.get('z')
        green = by_filter.get('i') or by_filter.get('r')
        blue = by_filter.get('g')
        if not (red and green and blue):
            return None
        return (
            f'{PS1_CUTOUT_URL}?ra={ra}&dec={dec}&size={size_pix}&format=jpg'
            f'&red={red}&green={green}&blue={blue}'
        )
    except Exception:
        logger.exception('PS1 cutout lookup failed for ra=%s dec=%s', ra, dec)
        return None


def _dss_url(ra, dec, size_arcmin=3.0):
    return (
        f'{DSS_CUTOUT_URL}?v=poss2ukstu_red&r={ra}&d={dec}'
        f'&e=J2000&h={size_arcmin}&w={size_arcmin}&f=gif&c=none'
    )


def get_field_cutout(ra, dec, size_arcmin=3.0):
    """
    Returns a dict describing the best available field cutout for the given
    coordinates:

        {'url': <image url>, 'source': 'DES' | 'PS1' | 'DSS', 'note': str}

    DES (via Legacy Survey DR10) is preferred for Dec < 32.375 (the DES/DECam
    footprint). Pan-STARRS1 (3PI) is used as the fallback for Dec > -30, and
    DSS as the final fallback for anything else (e.g. far northern fields).
    """
    if ra is None or dec is None:
        return {'url': None, 'source': None, 'note': 'Target has no coordinates.'}

    if dec < DES_DEC_LIMIT:
        return {
            'url': _legacy_survey_url(ra, dec, size_arcmin, layer='ls-dr10'),
            'source': 'DES',
            'note': 'DES DR (via DESI Legacy Surveys DR10)',
        }

    if dec > PS1_DEC_LIMIT:
        ps1_url = _ps1_url(ra, dec, size_arcmin)
        if ps1_url:
            return {'url': ps1_url, 'source': 'PS1', 'note': 'Pan-STARRS1 (3PI)'}

    return {
        'url': _dss_url(ra, dec, size_arcmin),
        'source': 'DSS',
        'note': 'Digitized Sky Survey (fallback)',
    }
