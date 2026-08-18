"""
MINTS quick target lookup.

Given a bare TNS name (e.g. "2024abc") or ZTF name (e.g. "ZTF24aaaaaaa"), query
TNS and/or ALeRCE to resolve coordinates, discovery info, and aliases, and
build (but not necessarily save) a `Target` plus a dict of extras/aliases.

This intentionally sits on top of the TNSDataService / AlerceDataService
classes that ship with tom_dataservices, rather than duplicating their HTTP
logic, so that MINTS stays in sync with upstream TOM Toolkit behavior.
"""
import json
import logging
import re

from tom_dataservices.dataservices import (
    get_data_service_class,
    NotConfiguredError,
    QueryServiceError,
)

logger = logging.getLogger(__name__)

TNS_NAME_RE = re.compile(r'^(AT|SN)?\s*(\d{4}[a-zA-Z]+)$')
ZTF_NAME_RE = re.compile(r'^ZTF\d{2}[a-zA-Z]{7}$', re.IGNORECASE)


class LookupError_(Exception):
    """Raised when a name can't be resolved by any configured data service."""
    pass


def classify_name(raw_name: str) -> str:
    """
    Guess whether a user-supplied string is a ZTF name or a TNS (IAU-style) name.

    :returns: 'ztf' or 'tns'
    """
    name = raw_name.strip()
    if ZTF_NAME_RE.match(name):
        return 'ztf'
    return 'tns'


def _strip_tns_prefix(name: str) -> str:
    match = TNS_NAME_RE.match(name.strip())
    if match:
        return match.group(2)
    return name.strip()


def lookup_by_tns_name(raw_name: str, user=None):
    """
    Query TNS for a target by its IAU name (with or without AT/SN prefix).

    :returns: (target, extras_already_saved) tuple. `target` is a saved
        `Target` instance (with aliases attached), or raises LookupError_.
    """
    try:
        service_cls = get_data_service_class('TNS')
    except ImportError as e:
        raise LookupError_(f'TNS data service is not available: {e}')

    if not service_cls.get_configuration('api_key') or not service_cls.get_configuration('bot_id'):
        raise LookupError_(
            'TNS is not configured yet. Set TNS_API_KEY and TNS_BOT_ID (from your TNS Bot account at '
            'https://www.wis-tns.org/user/register/bot) in settings.py or as environment variables.'
        )

    objname = _strip_tns_prefix(raw_name)
    service = service_cls(user=user)
    try:
        # NOTE: we build the object-lookup payload directly here rather than via
        # service.build_query_parameters(), because that method populates the
        # 'name' field (meant for the /search endpoint's cone/name search) and
        # leaves 'objname' blank -- but the /object endpoint we're hitting here
        # requires 'objname' specifically. Sending 'name' instead of 'objname'
        # is what TNS 400s on.
        query_params = {
            'api_key': service.get_credentials(),
            'data': json.dumps({'objname': objname, 'photometry': 0, 'spectroscopy': 0}),
        }
        results = service.query_service(query_params, url=service.get_urls('object_url'))
    except NotConfiguredError as e:
        raise LookupError_(
            'TNS is not configured yet. Ask your TOM administrator to set the '
            f'TNS API key in settings.py. ({e})'
        )
    except Exception as e:
        raise LookupError_(
            f'TNS lookup failed for "{raw_name}": {e} '
            '(if this is a 400 error, double check your TNS bot credentials and that you are '
            'querying the live TNS, not the sandbox)'
        )

    if not results or not results.get('objname'):
        raise LookupError_(f'No TNS object found matching "{raw_name}".')

    return service, results


def lookup_by_ztf_name(raw_name: str, user=None):
    """
    Query ALeRCE for a target by its ZTF object id.

    :returns: (service, results dict)
    """
    try:
        service_cls = get_data_service_class('ALeRCE')
    except ImportError as e:
        raise LookupError_(f'ALeRCE data service is not available: {e}')

    service = service_cls(user=user)
    try:
        query_params = service.build_query_parameters({
            'object_id': raw_name.strip(),
            'survey': 'ZTF',
            'classifiers': [],
        })
        results = service.query_service(query_params)
    except QueryServiceError as e:
        raise LookupError_(f'ALeRCE lookup failed for "{raw_name}": {e}')
    except Exception as e:
        raise LookupError_(f'ALeRCE lookup failed for "{raw_name}": {e}')

    if not results:
        raise LookupError_(f'No ALeRCE object found matching "{raw_name}".')

    return service, results[0]


def resolve_and_create_target(raw_name: str, user=None, request=None):
    """
    Top-level helper used by the "Add Object" view. Tries the data service
    that matches the guessed name style first, then falls back to the other
    one, so that e.g. a ZTF name that was also given a TNS designation can
    still be found either way.

    :returns: saved `Target` instance
    :raises LookupError_: if neither service can resolve the name
    """
    name = raw_name.strip()
    if not name:
        raise LookupError_('Please enter a TNS or ZTF name.')

    order = ['ztf', 'tns'] if classify_name(name) == 'ztf' else ['tns', 'ztf']

    errors = []
    for kind in order:
        try:
            if kind == 'tns':
                service, result = lookup_by_tns_name(name, user=user)
            else:
                service, result = lookup_by_ztf_name(name, user=user)
            target = service.to_target(result, request=request)
            # Best-effort: also try to pull in aliases/photometry from the OTHER
            # service if the target doesn't have them yet, so a TNS-created
            # target also picks up its ZTF alias and vice versa.
            try:
                _enrich_with_other_service(target, kind, user=user, request=request)
            except Exception:
                logger.exception('Non-fatal error enriching target %s from secondary service', target.name)
            return target
        except LookupError_ as e:
            errors.append(str(e))
            continue

    raise LookupError_(
        f'Could not resolve "{raw_name}" via TNS or ALeRCE. ' + ' '.join(errors)
    )


def _enrich_with_other_service(target, already_used: str, user=None, request=None):
    """Try the other service (by alias name) to backfill aliases/extras."""
    other_kind = 'tns' if already_used == 'ztf' else 'ztf'
    candidate_names = [n for n in target.names]

    for candidate in candidate_names:
        try:
            if other_kind == 'tns' and TNS_NAME_RE.match(candidate) or candidate.upper().startswith('AT') \
                    or candidate.upper().startswith('SN'):
                service, result = lookup_by_tns_name(candidate, user=user)
            elif other_kind == 'ztf' and ZTF_NAME_RE.match(candidate):
                service, result = lookup_by_ztf_name(candidate, user=user)
            else:
                continue
            aliases = result.get('aliases', []) or service.query_aliases(target=target)
            service.to_aliases(target, aliases)
            return
        except LookupError_:
            continue
