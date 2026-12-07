import copy
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404  # the toolkit's script only: an argument list, no shell
from typing import Any

import data_entry_db
import revision
import target_rule

logger = logging.getLogger(__name__)

# A failure is answered with a fixed text; the exception and its traceback go to the service's log (finding U-006;
# Documentation/adr/0050-error-answers.md). The official code answered "Internal Server Error - " + str(e). An answer
# made from an exception carries "# own message" when the exception is this code's own refusal (its text written here).
INTERNAL_ERROR = "Internal server error: see the data entry service's log"

# Pattern for validating GS1 AI data strings before passing to subprocess
_GS1_AI_DATA_PATTERN = re.compile(r'^[\w()./:%-]+$')


def _call_gs1_toolkit(ai_data_string: str) -> bool:
    global process
    if not _GS1_AI_DATA_PATTERN.match(ai_data_string):
        logger.warning("_call_gs1_toolkit: rejected unsafe input: %s", ai_data_string)
        return False

    node_path = "/usr/bin/node"
    toolkit_path = "/app/gs1-digitallink-toolkit/callGS1encoder.js"

    try:
        process = subprocess.Popen([node_path, toolkit_path, ai_data_string],  # nosec B603  # fixed program and script, no shell
                                   stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE)

        stdout, stderr = process.communicate(timeout=10)

        if process.returncode != 0:
            logger.warning("_call_gs1_toolkit error: %s", stderr.decode('utf-8'))
            return False

        return True

    except subprocess.TimeoutExpired:
        process.kill()
        logger.error("_call_gs1_toolkit: subprocess timed out for input: %s", ai_data_string)
        return False
    except Exception as e:
        logger.error("_call_gs1_toolkit: unexpected error: %s", e)
        return False


def _test_gs1_digital_link_syntax(url: str) -> bool:
    # To do this we make a command line call to the GS1 Digital Link Validator at
    # /app/gs1-digitallink-toolkit/callGS1encoder.js and pass the URL as an ai data string parameter.
    # For example /01/09521234543213/10/LOT/21/SERIAL becomes
    # (01)09521234543213(10)LOT(21)SERIAL
    # We then call the toolkit and return the true/false result.
    try:
        url_parts = url.split('/')
        # add the identifier
        ai_data_string = f"({url_parts[1]}){url_parts[2]}"

        # add the qualifiers (up to three - CPV, LOT and SERIAL for GTINs, or GLNX for GLNs)
        if len(url_parts) > 3:
            for i in range(3, len(url_parts), 2):
                ai_data_string += f"({url_parts[i]}){url_parts[i + 1]}"

        # call the toolkit
        return _call_gs1_toolkit(ai_data_string)

    except (IndexError, TypeError) as e:
        logger.warning("_test_gs1_digital_link_syntax: malformed URL %s: %s", url, e)
        return False


# The primary keys of GS1 Digital Link (GS1 Digital Link URI Syntax 1.7, section 4.3; the AIs with "dlpkey" in the GS1
# Barcode Syntax Dictionary, as portal/gs1.py PRIMARY_KEYS reads them - dev-tests compare the two lists). An anchor is
# "/" + one of these + "/" + a value of printable ASCII characters other than "/" and space
# (Documentation/adr/0049-data-entry-anchors.md).
KEY_AIS: frozenset[str] = frozenset({'00', '01', '253', '255', '401', '402', '414', '415', '417', '8003', '8004',
                                     '8006', '8010', '8013', '8017', '8018'})
_ANCHOR = re.compile(r'/([0-9]{2,4})/([!-.0-~]+)')   # the value: printable ASCII, no "/" and no space


def entry_anchor(entry: dict[str, Any]) -> Any:
    """The anchor of an entry: a v3 entry's "anchor", or the one a v2 entry's key type and key make."""
    if 'identificationKeyType' in entry or 'identificationKey' in entry:
        key_type, key = entry.get('identificationKeyType'), entry.get('identificationKey')
        return f"/{key_type}/{key}" if isinstance(key_type, str) and isinstance(key, str) else None
    return entry.get('anchor')


def anchor_problem(entry: dict[str, Any]) -> str | None:
    """Why the entry's anchor cannot be stored, or None. An anchor is /AI/value: exactly two slashes, a primary key
    AI and a value of printable ASCII characters other than "/" and space (GS1 values are ASCII). The official API
    stored an anchor of any shape under a document id with every "/" turned into "_", skipping the registration and
    value checks for anything but two slashes, and read every "_" back as "/": /8004/A_B and /8004/A/B were the same
    document (finding U-004)."""
    anchor = entry_anchor(entry)
    match = _ANCHOR.fullmatch(anchor) if isinstance(anchor, str) else None
    if not match or match.group(1) not in KEY_AIS:
        shown = repr(anchor[:80]) if isinstance(anchor, str) else 'missing'
        return (f"anchor {shown}: an anchor is /AI/value, a GS1 primary key ({', '.join(sorted(KEY_AIS, key=int))}) "
                f"and its value, with no other slash, no spaces and no characters outside printable ASCII")
    return None


# The qualifiers each primary key accepts in a registration (GS1 Digital Link URI Syntax 1.7, section 4.9);
# keys not listed accept none. AI 8020 is required with AI 415.
KEY_QUALIFIERS: dict[str, set[str]] = {
    '01': {'22', '10', '21', '235'}, '8006': {'22', '10', '21'}, '8010': {'8011'}, '414': {'254', '7040'},
    '415': {'8020'}, '417': {'7040'}, '8004': {'7040'}, '8017': {'8019'}, '8018': {'8019'},
}
REQUIRED_QUALIFIERS: dict[str, str] = {'415': '8020'}
# Qualifiers that a serial-number record may keep as information only (GS1-Conformant Resolver 1.2.1,
# section 2.5.9, rule 2: with AI 21, AI 22 and AI 10 do not define the registration). They are stored,
# returned and searchable, but the resolver never uses them to choose a record.
INFORMATIVE_QUALIFIERS: dict[str, set[str]] = {'01': {'22', '10'}, '8006': {'22', '10'}}


# Control characters are never GS1 data (character sets 82, 39 and 64 are printable ASCII). A NUL cannot even be passed to
# the toolkit's script as an argument (subprocess refuses it: the API answered 500, finding F-035), and a C library reads
# a string only up to it; the others are refused here too, before the engine, with the same message.
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')


def _qualifier_ais(qualifiers: Any, field: str) -> list[str]:
    """The AIs of a qualifier list ([{AI: value}, ...]); raises ValueError when the list is malformed."""
    if qualifiers is None:
        return []
    if not isinstance(qualifiers, list):
        raise ValueError(f'{field} must be a list of one-entry objects')
    ais = []
    for item in qualifiers:
        if not isinstance(item, dict) or len(item) != 1:
            raise ValueError(f'{field} must be a list of one-entry objects')
        (ai, value), = item.items()
        if not isinstance(ai, str) or not isinstance(value, str) or not value:
            raise ValueError(f'{field}: each entry needs an AI and a non-empty value')
        if _CONTROL.search(value):
            raise ValueError(f'{field}: the value of AI {ai[:8]} holds a control character')
        if ai in ais:
            raise ValueError(f'{field}: AI {ai} appears twice')
        ais.append(ai)
    return ais


def registration_problem(entry: dict[str, Any]) -> str | None:
    """Why a v3 entry cannot be registered, or None. Checks the qualifiers against the primary key
    (URI Syntax 1.7, section 4.9) and the registration rules of GS1-Conformant Resolver 1.2.1, section
    2.5.9: AI 235 stands alone (rule 1) and, with AI 21, AI 22 and AI 10 are not part of the
    registration (rule 2) - they may be kept as informativeQualifiers instead."""
    problem = anchor_problem(entry)
    if problem or 'anchor' not in entry:
        return problem   # a v2 document has no qualifier lists: only its anchor is checked here
    key = entry['anchor'].split('/')[1]
    try:
        ais = _qualifier_ais(entry.get('qualifiers'), 'qualifiers')
        informative = _qualifier_ais(entry.get('informativeQualifiers'), 'informativeQualifiers')
    except ValueError as error:
        return str(error)   # own message: _qualifier_ais() refuses with its own text
    allowed = KEY_QUALIFIERS.get(key, set())
    for ai in ais:
        if ai not in allowed:
            return f'AI {ai} is not a qualifier of AI {key}'
    required = REQUIRED_QUALIFIERS.get(key)
    if required and required not in ais:
        return f'AI {key} needs the qualifier AI {required}'
    if '235' in ais and len(ais) > 1:
        return 'AI 235 cannot be combined with other qualifiers (GS1-Conformant Resolver, section 2.5.9, rule 1)'
    if '21' in ais and ({'22', '10'} & set(ais)):
        return ('with AI 21, AI 22 and AI 10 cannot be part of the registration (GS1-Conformant Resolver, '
                'section 2.5.9, rule 2); send them as informativeQualifiers')
    if informative:
        if '21' not in ais or key not in INFORMATIVE_QUALIFIERS:
            return 'informativeQualifiers are only accepted on a serial number (AI 21) of AI 01 or AI 8006'
        for ai in informative:
            if ai not in INFORMATIVE_QUALIFIERS[key]:
                return f'AI {ai} cannot be an informative qualifier'
    return None


# The values of a registration checked by the GS1 Barcode Syntax Engine (conformance review F11): check digits,
# formats, character sets and the associations between AIs, as the portal checks them. The engine of this image is
# called through the toolkit's script with the element string as one argument (no shell). A value written as a
# template, e.g. {lotnumber}, is left out of the check: records made by other tools use them.
TOOLKIT = os.environ.get("DATA_ENTRY_TOOLKIT", "/app/gs1-digitallink-toolkit/callGS1encoder.js")
# GS1's character sets 82 and 39 (GS1 General Specifications, 7.11): the values of every key and qualifier
_GS1_CHARS = frozenset("!\"%&'()*+,-./0123456789:;<=>?ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghijklmnopqrstuvwxyz#")
_TEMPLATE = re.compile(r'^\{[^{}]*\}$')
_toolkit_missing_noted = False


def _engine_accepts(element_string: str) -> tuple[bool | None, str]:
    """(True, "") or (False, the engine's message) for an element string; (None, "") when the engine is not
    installed (development without the image), in which case values are not checked."""
    global _toolkit_missing_noted
    node = shutil.which("node") or "/usr/bin/node"
    if not os.path.exists(TOOLKIT) or not os.path.exists(node):
        if not _toolkit_missing_noted:
            logger.warning("GS1 Barcode Syntax Engine not found (%s): registration values are not checked", TOOLKIT)
            _toolkit_missing_noted = True
        return None, ""
    try:
        run = subprocess.run([node, TOOLKIT, element_string], capture_output=True, timeout=10,  # nosec B603  # as above
                             cwd=os.path.dirname(TOOLKIT))
    except subprocess.TimeoutExpired:
        logger.error("GS1 Barcode Syntax Engine: no answer for %s", element_string)
        return False, "the GS1 Barcode Syntax Engine did not answer"
    except ValueError:      # a character no argument can hold (registration_problem refuses them first; F-035)
        return False, "a value holds a character that cannot be checked"
    if run.returncode == 0:
        return True, ""
    text = (run.stdout or run.stderr or b"").decode("utf-8", errors="replace").strip().splitlines()
    message = next((line.split("Error: ", 1)[1] for line in text if "Error: " in line), "refused")
    return False, message[:200]


def value_problem(entry: dict[str, Any]) -> str | None:
    """Why the values of a v3 entry are not valid GS1 data, or None: the key, its qualifiers and its informative
    qualifiers as one element string, checked by the GS1 Barcode Syntax Engine; template values left out."""
    anchor = entry.get('anchor')
    if not isinstance(anchor, str) or anchor.count('/') != 2 or not anchor.startswith('/'):
        return None
    key, value = anchor.split('/')[1:]
    if _TEMPLATE.match(value):
        return None
    pairs = [(key, value)]
    for field in ('qualifiers', 'informativeQualifiers'):
        for item in entry.get(field) or []:
            (ai, qualifier_value), = item.items()
            if not _TEMPLATE.match(qualifier_value):
                pairs.append((ai, qualifier_value))
    # in a bracketed element string a "(" inside a value is written "\("
    element_string = ''.join(f'({ai}){v.replace("(", chr(92) + "(")}' for ai, v in pairs)
    # The element string gives a meaning to characters outside GS1's sets: a value ending in "\" escapes the next AI's
    # bracket, one ending in "|" is read without it, so the engine checked another reading than the value stored
    # (finding F-037). Every key and qualifier is of set 82 or set 39; anything else is refused before the engine.
    for ai, v in pairs:
        if not _GS1_CHARS.issuperset(v):
            return f"{element_string} is not valid GS1 data: AI ({ai}): a character outside GS1's character sets 82 and 39"
    accepted, message = _engine_accepts(element_string)
    if accepted is False:
        return f'{element_string} is not valid GS1 data: {message}'
    return None


def _sent_hrefs(entry: dict[str, Any]) -> list:
    """The targets an entry sends, in order: a v3 entry's links (or a PUT body's), a v2 entry's responses."""
    if 'identificationKeyType' in entry:
        items, field = entry.get('responses'), 'targetUrl'
    else:
        items, field = entry.get('links'), 'href'
    return [item.get(field) if isinstance(item, dict) else None for item in items] if isinstance(items, list) else []


def _stored_hrefs(entry: dict[str, Any]) -> set[str]:
    """The targets already stored in the document of the entry's key (none for a new key or an entry without one)."""
    try:
        result = data_entry_db.read_document(convert_path_to_document_id(entry_anchor(entry)))
    except (KeyError, TypeError, ValueError, AttributeError):
        return set()
    return target_rule.document_hrefs(result.get('data')) if result.get('response_status') == 200 else set()


def target_problem(entry: dict[str, Any], stored: set[str] | None = None) -> str | None:
    """Why a target of the entry cannot be stored (Documentation/adr/0048-data-entry-target-rule.md), or None: every
    target must be an https address with a public host name, as the portal's (ADR 0037), unless the key's document
    already holds it (stored; read when not given). The official API stored any href: javascript:, data:, http:,
    addresses inside the operator's network (finding U-003)."""
    sent = _sent_hrefs(entry)
    if not sent:
        return None
    return target_rule.hrefs_problem(sent, _stored_hrefs(entry) if stored is None else stored)


def validate_documents(data: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    """What POST /new would refuse in these entries, without storing anything: {"problems": [{"item", "error"}]}
    (item counted from 1). Clients that rewrite a whole document (the API deletes documents only) ask first, so
    that they never delete what they could not write back."""
    items = data if isinstance(data, list) else [data]
    problems = []
    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            problems.append({"item": position, "error": "not an object"})
            continue
        problem = registration_problem(item) or target_problem(item) or value_problem(item)
        if problem:
            problems.append({"item": position, "error": problem})
    return {"response_status": 200, "problems": problems}


def _validate_data(data: dict[str, Any]) -> dict[str, Any]:
    # TODO - Implement data validation using calls to your own applications where necessary.
    #        For example, you may wish to ensure a product with matching GTIN exists in your product database,
    #        or confirm that the 'href' web location exists and is accessible.
    #        Simply adjust the validation logic as needed to fit your specific requirements and return
    #        the data object (adjusted if necessary) or add Exception Throw logic to stop data entry of this document.
    #        By default, the document is returned unchanged.
    return data


def _convert_v2_to_v3(data_entry_v2_doc: dict[str, Any]) -> dict[str, Any]:
    rec_v3 = {
        'anchor': "/" + data_entry_v2_doc['identificationKeyType'] + "/" + data_entry_v2_doc['identificationKey'],
        'itemDescription': data_entry_v2_doc['itemDescription'],
        'defaultLinktype': '',
        'qualifiers': [],
        'links': []
    }
    if 'qualifierPath' in data_entry_v2_doc and data_entry_v2_doc['qualifierPath'] != '/':
        key_pairs = data_entry_v2_doc['qualifierPath'][1:].split('/')
        rec_v3['qualifiers'] = [{key_pairs[i]: key_pairs[i + 1]} for i in range(0, len(key_pairs), 2)]
    else:
        del rec_v3['qualifiers']

    logger.info('There are %d responses to process', len(data_entry_v2_doc['responses']))
    for response in data_entry_v2_doc['responses']:
        link = {
            'linktype': response['linkType'],
            'href': response['targetUrl'],
            'title': response['linkTitle'],
            'type': response['mimeType']
        }

        # This statement deals with the fact that GS1 Global Office Resolver data entry v2 format uses
        # 'language' and 'public' whereas the Resolver CE v2 format uses 'ianaLanguage' and 'active'.
        if 'language' in response:
            link['public'] = True
            link['hreflang'] = [response['language']]
        else:
            link['active'] = True
            link['hreflang'] = [response['ianaLanguage']]

        if 'context' in response and isinstance(response['context'], list):
            link['context'] = response['context']

        if 'defaultLinkType' in response:
            rec_v3['defaultLinktype'] = response['linkType']

        # Now we must see if rec_v3['links'] already has a link with the same linktype and the same href.
        # If so, we must append the hreflang to the hreflang list in that existing link.
        # If not, we must append the link to rec_v3['links'].
        found = False
        for link_existing in rec_v3['links']:
            if link_existing['linktype'] == link['linktype'] and link_existing['href'] == link['href']:
                # first make sure that the language is not already in the list (the language of either format: the
                # official code read 'language' here, so a Resolver CE v2 entry with two languages for one link was
                # refused, "Missing key during conversion"; ADR 0067)
                language = link['hreflang'][0]
                if language not in link_existing['hreflang']:
                    link_existing['hreflang'].append(language)
                found = True
                break

        if not found:
            rec_v3['links'].append(link)

    return rec_v3


# Transforms the provided mongo linkset format into the more compact Resolver CE v3 data entry format.
def _convert_mongo_linkset_to_v3(mongo_linkset_format: dict[str, Any]) -> list[dict[str, Any]] | None:
    """
    Transforms the provided mongo linkset format into the more compact Resolver CE v3 data entry format.
    """
    try:
        output_items = []

        for item in mongo_linkset_format['data']:
            output_item = {
                'anchor': document_id_to_anchor(mongo_linkset_format['_id']),
                'itemDescription': '',
                'defaultLinktype': mongo_linkset_format['defaultLinktype'],
                'links': []
            }

            if 'qualifiers' in item:
                qualifiers = item['qualifiers']
            else:
                qualifiers = None

            # Batch and variant kept as information on a serial-number record (portal extension)
            if item.get('informativeQualifiers'):
                output_item['informativeQualifiers'] = item['informativeQualifiers']

            for linkset in item['linkset']:
                for key in linkset:
                    # gs1:defaultLink is stored as the derived default (one object: href and title), except when
                    # the record has links of that type itself: they replace it as a list, and are returned like
                    # any other link (the portal's item page and explicit default links, ADR 0011)
                    derived_default = key == 'https://gs1.org/voc/defaultLink' and not isinstance(linkset[key], list)
                    if key.startswith(
                            'https://gs1.org/voc/') and not derived_default and key != 'https://gs1.org/voc/defaultLinkMulti':
                        linktype = 'gs1:' + key.split('/')[-1]
                        output_item['itemDescription'] = linkset['itemDescription']

                        # qualifiers are optional
                        if qualifiers is not None and qualifiers != []:
                            output_item['qualifiers'] = qualifiers

                        for link in linkset[key]:
                            if 'context' in link:
                                context = link['context']
                            else:
                                context = []

                            output_link = {
                                'linktype': linktype,
                                'href': link['href'],
                                'title': link['title'],
                                'type': link.get('type'),
                                'hreflang': link.get('hreflang'),
                            }

                            # context is optional
                            if context is not None and context != []:
                                output_link['context'] = context

                            if link.get('fwqs') is False:
                                output_link['fwqs'] = False

                            output_item['links'].append(output_link)

                output_items.append(output_item)

        return output_items


    except KeyError as key_error:
        logger.error('Missing key during conversion: %s', key_error)
        return None
    except ValueError as value_error:
        logger.error('Type error occurred: %s', value_error)
        return None
    except Exception as e:
        logger.error('Unexpected error during conversion: %s', e)
        return None


def _author_db_linkset_document(data_entry_format: dict[str, Any]) -> dict[str, Any]:
    try:
        # First we must check if this a v2 or v3 document, and convert it to v3 if it's v2
        if 'identificationKeyType' in data_entry_format:
            logger.info('Converting v2 to v3')
            data_entry_format = _convert_v2_to_v3(data_entry_format)
        elif 'anchor' in data_entry_format:
            logger.debug('Document is already in v3 format')
        else:
            return {"response_status": 400, "error": "Invalid data format: " + str(data_entry_format)}

        default_linktype = data_entry_format['defaultLinktype']

        doc_id = convert_path_to_document_id( data_entry_format["anchor"])

        database_doc = {
            "_id": doc_id,
            "defaultLinktype": default_linktype,
            "data": []
        }

        data = {
            "qualifiers": [],
            "linkset": []
        }

        if "qualifiers" in data_entry_format:
            data["qualifiers"] = data_entry_format["qualifiers"]
        if data_entry_format.get("informativeQualifiers"):
            data["informativeQualifiers"] = data_entry_format["informativeQualifiers"]

        # Now we construct the linkset object
        linkset_obj = {}

        for link in data_entry_format["links"]:
            linktype = "https://gs1.org/voc/" + link["linktype"].split(':')[1]
            if linktype not in linkset_obj:
                linkset_obj[linktype] = []

            linkset_entry = {
                "href": link["href"],
                "title": link["title"],
                "type": link.get("type"),
                "hreflang": link.get("hreflang"),
            }
            if "context" in link:
                linkset_entry["context"] = link["context"]
            # "fwqs" (forward query strings) is defined in GS1's official linkset schema.
            # It is stored only when switched off; when absent the query string is passed on (section 2.12 default).
            if link.get("fwqs") is False:
                linkset_entry["fwqs"] = False

            linkset_obj[linktype].append(linkset_entry)

            # Check is this linktype is the default linktype:
            if default_linktype == link['linktype']:
                # If we are dealing with multiple languages, append 'defaultLinkMulti' to the linkset_obj
                if isinstance(linkset_entry['hreflang'], list) and len(linkset_entry['hreflang']) > 1:
                    linkset_obj['https://gs1.org/voc/defaultLinkMulti'] = linkset_entry

                # 'defaultLink' with only href and title: the FIRST link of the default type, as the portal and
                # the API describe it (the official loop kept the last one; GS1-Conformant Resolver 2.5.8)
                if 'defaultLink' not in linkset_obj:
                    linkset_obj['defaultLink'] = {
                        "href": link['href'],
                        "title": link['title']
                    }

        if 'defaultLink' not in linkset_obj:
            # The official code went on to a KeyError, which create_document() returned without a status
            return {"response_status": 400, "error": f"No link of the default link type {default_linktype}"}

        # finally we re-arrange 'defaultLink' to be the first element in the list and
        # defaultLinkMulti to be the second element in the list:
        rearranged_linkset_obj = {
            "anchor": data_entry_format["anchor"],
            "itemDescription": data_entry_format["itemDescription"],
            'https://gs1.org/voc/defaultLink': linkset_obj['defaultLink']
        }
        if 'defaultLinkMulti' in linkset_obj:
            rearranged_linkset_obj['defaultLinkMulti'] = linkset_obj['defaultLinkMulti']

        for key in linkset_obj:
            if key not in ['defaultLink', 'defaultLinkMulti']:
                rearranged_linkset_obj[key] = linkset_obj[key]

        linkset_obj = rearranged_linkset_obj
        data["linkset"].append(linkset_obj)

        database_doc["data"].append(data)

        return {"response_status": 200, "data": database_doc}

    except KeyError as key_error:
        logger.error('Missing key during conversion: %s', key_error)
        # own message: the name of the field the entry lacks
        return {"response_status": 400, "error": f'Missing key during conversion: {key_error}'}

    except Exception:
        logger.error('_author_linkset_document: Error processing document', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}


def _do_qualifiers_match(qualifiers1: list[dict[str, str]], qualifiers2: list[dict[str, str]]) -> bool:
    # qualifiers are lists in the document with up to three sets of AI codes and values:
    #      [{'aiCode1': 'aiValue1'}, {'aiCode2': 'value2'}{'aiCode2': 'value2'}
    # They may be in a different order, so we need to check for a match.
    # Are they the same length?
    if len(qualifiers1) != len(qualifiers2):
        return False

    # Loop through each qualifier - are the qualifiers the same?
    for qualifier1 in qualifiers1:
        if qualifier1 not in qualifiers2:
            return False

    return True


# Process the document for insertion or update in the database
WRITE_ATTEMPTS = 3


class _Refused(Exception):
    """An answer other than a write (404, 400...) decided while changing a document read by _write_document."""
    def __init__(self, body: dict[str, Any], status: int):
        super().__init__(body.get('error'))
        self.body, self.status = body, status


Precondition = tuple[list[str] | None, list[str] | None]
"""The entity tags of a write's If-Match and If-None-Match headers (ADR 0058), each None when absent."""

PRECONDITION_FAILED = "Record changed since it was read"


def _require(precondition: Precondition | None, entry: dict[str, Any] | None) -> None:
    """Raises _Refused 412 when the preconditions of the request (ADR 0058) fail for the record as just read by
    _write_document (entry: its v3 form, None when it does not exist). Called inside the write's change function, so
    the check and the conditional write are one step: a writer between them makes the write fail and the check run
    again on the new read."""
    if precondition and revision.problem(entry, *precondition):
        raise _Refused({"response_status": 412, "error": PRECONDITION_FAILED, "revision": revision.of(entry)}, 412)


def _entry_v3(document: dict[str, Any] | None, index: int | None) -> dict[str, Any] | None:
    """The v3 form of the document's entry at index (as GET gives it), None for no document or no index."""
    if document is None or index is None:
        return None
    entries = _convert_mongo_linkset_to_v3(document) or []
    return entries[index] if index < len(entries) else None


def _write_document(document_id: str, change) -> tuple[dict[str, Any], int]:
    """
    Every write of a key's document (ADR 0027): reads it, lets change(stored) build the new document from a copy of
    what was read (stored is None when the key has no document), and writes it only while the stored document is
    still the one read: create_document() refuses an _id another writer created in the meantime, and
    write_document_if_unchanged() a document another writer changed or deleted (a document whose records are all gone
    is deleted). On such a refusal the operation starts again from a new read, so the other writer's change is kept
    and this one applied on top of it; after WRITE_ATTEMPTS refusals the answer is 409 with nothing written.
    change returns (new document, answer), answer(write_result) being the operation's (body, status); it raises
    _Refused for any other answer. The official code replaced the document by its _id alone, so of two writers
    that read the same document the second undid the first while both were told it had worked (F-009).
    """
    for _ in range(WRITE_ATTEMPTS):
        read_result = data_entry_db.read_document(document_id)
        status = read_result['response_status']
        if status not in (200, 404):
            return read_result, status
        stored = read_result['data'] if status == 200 else None
        try:
            document, answer = change(copy.deepcopy(stored))
        except _Refused as refused:
            # own message: the refusal written by the change
            return refused.body, refused.status
        if stored is None:
            write_result = data_entry_db.create_document(document)
        else:
            write_result = data_entry_db.write_document_if_unchanged(document, stored)
        if write_result['response_status'] in (200, 201):
            return answer(write_result)
        if write_result['response_status'] != 409:
            return write_result, write_result['response_status']
        logger.info('Document %s changed by another writer while it was being written: read again', document_id)
    return {"response_status": 409,
            "error": f"Document {document_id} kept changing under other writers; nothing was written"}, 409


def _process_document_upsert(authored_doc: dict[str, Any],
                             precondition: Precondition | None = None) -> tuple[dict[str, Any], int]:
    """
    Writes every entry of authored_doc (several when a list sent to POST /new has more than one record of the key):
    an entry with the qualifiers of a stored one, or of one before it in authored_doc, is merged into it; any other
    is added. The document is written once, at the end, conditionally (_write_document). The official code returned
    after the first entry when the document existed, so the other records of a list were dropped with a 201, and a
    new document kept a record sent twice as two entries with the same qualifiers; it also answered 200 when the
    update itself failed. The preconditions (ADR 0058) hold for each record the entries name; the answer gives the
    record's new revision when authored_doc names one record.
    """
    def change(document):
        for entry in authored_doc['data']:
            index = None if document is None else next(
                (i for i, e in enumerate(document['data'])
                 if _do_qualifiers_match(e['qualifiers'], entry['qualifiers'])), None)
            _require(precondition, _entry_v3(document, index))
        if document is None:
            logger.info('Document does not exist: %s', authored_doc['_id'])
            document = {**copy.deepcopy(authored_doc), 'data': []}
            created = True
        else:
            logger.info('Document already exists in database: %s', authored_doc['_id'])
            created = False

        for entry in copy.deepcopy(authored_doc['data']):
            # each entry consists of qualifiers and linkset; the qualifiers may be in a different order
            existing_db_entry = next((e for e in document['data']
                                      if _do_qualifiers_match(e['qualifiers'], entry['qualifiers'])), None)
            if existing_db_entry is not None:
                # If the qualifiers match, merge the links as PUT does: the official extend() added a second
                # linkset object, so sending the same record again duplicated every link (official pull
                # request #128, whose fix compared the linkset objects themselves, which carry no linktype)
                existing_db_entry.update(_merged_entry(document, existing_db_entry, entry))
                if 'informativeQualifiers' in entry:
                    existing_db_entry['informativeQualifiers'] = entry['informativeQualifiers']
            else:
                # If the qualifiers don't match, add the entry to the document
                document['data'].append(entry)

        new_revision = None
        if len(authored_doc['data']) == 1:
            index = next((i for i, e in enumerate(document['data'])
                          if _do_qualifiers_match(e['qualifiers'], authored_doc['data'][0]['qualifiers'])), None)
            new_revision = revision.of(_entry_v3(document, index))
        if created:
            return document, lambda result: ({"entry": authored_doc['_id'], "result": result,
                                              "revision": new_revision}, 201)
        return document, lambda result: ({"entry": authored_doc['_id'],
                                          "qualifiers": authored_doc['data'][0]['qualifiers'], "result": result,
                                          "revision": new_revision}, 200)

    try:
        return _write_document(authored_doc['_id'], change)

    except Exception:
        logger.error('_process_document_insert: Error processing document', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}, 500


def _author_db_linkset_list(data_list: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        transformed_data_list = []
        for data in data_list:
            linkset_result = _author_db_linkset_document(data)

            if linkset_result['response_status'] != 200:
                # If there's an error, return the linkset_result which contains the error status and message
                return linkset_result

            else:
                linkset_doc = linkset_result['data']

                # Now we check if there is already a document with the same '_id' in the transformed_data_list
                # If there is, we append the 'data' list to the existing document
                # If there isn't, we append the document to the transformed_data_list
                found = False
                for transformed_data in transformed_data_list:
                    if transformed_data['_id'] == linkset_doc['_id']:
                        transformed_data['data'].extend(linkset_doc['data'])
                        found = True
                        break
                if not found:
                    transformed_data_list.append(linkset_doc)

        return {"response_status": 200, "data": transformed_data_list}

    except Exception:
        logger.error('_author_mongo_linkset_list: Error processing document', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}

def convert_path_to_document_id(path: str) -> str:
    """The document id of an anchor: '/8004/A_B' -> '8004_A_B'. Only /AI/value has one (ADR 0049): the AI is digits
    only, so the first "_" of an id ends it and the value keeps its own "_" - an id names one anchor and back. The
    official function joined every segment with "_", so /8004/A/B and /8004/A_B had the same id (finding U-004)."""
    match = _ANCHOR.fullmatch(path) if isinstance(path, str) else None
    if not match:
        raise ValueError("an anchor is /AI/value, with no other slash, no spaces and no characters outside "
                         "printable ASCII")
    return f"{match.group(1)}_{match.group(2)}"


def document_id_to_anchor(document_id: str) -> str:
    """The anchor of a document id: '8004_A_B' -> '/8004/A_B' (the first "_" only; the official code turned every
    "_" into "/", so a value with "_" came back under another anchor)."""
    return '/' + document_id.replace('_', '/', 1)


def create_document(data: dict[str, Any] | list[dict[str, Any]],
                    precondition: Precondition | None = None) -> tuple[dict[str, Any] | list[dict[str, Any]], int]:
    """POST /new: one record, or a list of records, each written into its key's document (merged into a record with
    the same qualifiers); the preconditions (ADR 0058), if any, hold for every record named."""
    try:
        # If 'data' is a list
        if isinstance(data, list):
            logger.info('Processing list of %d items', len(data))
            create_results_list = []  # Initialize a list to store results

            for position, item in enumerate(data, start=1):
                problem = (registration_problem(item) or target_problem(item) or value_problem(item)) \
                    if isinstance(item, dict) else None
                if problem:
                    return {"response_status": 400, "error": f"Item {position}: {problem}"}, 400

            authored_db_linkset_result = _author_db_linkset_list(data)

            if authored_db_linkset_result['response_status'] != 200:
                return authored_db_linkset_result, authored_db_linkset_result['response_status']

            else:
                authored_db_linkset_docs = authored_db_linkset_result['data']

                # Iterate over each item in the data list
                for item in authored_db_linkset_docs:
                    logger.info('Processing item: %s', item['_id'])
                    validated_doc = _validate_data(item)

                    # Use upsert: if the document exists its linksets are merged;
                    # if it does not exist a new document is created.  This is the
                    # same behaviour as the single-item (dict) path and avoids the
                    # data-loss / race-condition issues of DELETE + CREATE.
                    create_result, status = _process_document_upsert(validated_doc, precondition)
                    logger.info('Result: %s Status: %s', create_result, status)

                    # Stop at the first item not written (a document that kept changing is a 409): the official
                    # code answered 201 for the whole list whatever happened to each item
                    if status not in (200, 201):
                        return {"response_status": status, "error": f"{item['_id']}: {create_result.get('error')}",
                                "written": create_results_list}, status

                    # Append the result to the results list
                    create_results_list.append(create_result)

                # Once all items have been processed, return the total result list and the successful status 201
                return create_results_list, 201

            # If 'data' is a dictionary (i.e., a single entry and not a list)
        elif isinstance(data, dict):
            problem = registration_problem(data) or target_problem(data) or value_problem(data)
            if problem:
                return {"response_status": 400, "error": problem}, 400
            authored_linkset_doc = _author_db_linkset_document(data)
            if authored_linkset_doc['response_status'] != 200:
                return authored_linkset_doc, authored_linkset_doc['response_status']
            validated_doc = _validate_data(authored_linkset_doc)

            # Process the single 'data' entry for insertion using the helper function and get the result and status
            create_result, status = _process_document_upsert(validated_doc['data'], precondition)
            return create_result, status  # Return the result and status

        # If 'data' is not a list nor a dictionary, return an error response (with its status: the official code
        # returned the dictionary alone, which the namespace unpacked as body and status)
        else:
            return {"response_status": 400, "error": "Invalid data format: the body is a JSON object or a list of "
                                                     "objects"}, 400

    except Exception:
        logger.error('create_document: Error processing the body', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}, 500


def read_document(document_id: str) -> dict[str, Any]:
    try:
        # get the document from the database
        result = data_entry_db.read_document(document_id)

        # If found in the database, convert the document to the v3 format.
        # If not found, return the result as is (with the 404 status)
        if result['response_status'] == 200:
            result['data'] = _convert_mongo_linkset_to_v3(result['data'])

        return result

    except Exception as e:
        return {"response_status": 500, "error": "Internal Server Error"}


def read_summary(include_links: bool = False) -> dict[str, Any]:
    """
    One line per entry (anchor + qualifier set) of every document: anchor, qualifiers, item
    description, default link type and number of links (and the links themselves when
    include_links is set). Lets a client list, search or export all records with a single request
    instead of reading every document.
    """
    try:
        result = data_entry_db.read_all_documents()
        if result['response_status'] != 200:
            return result

        summary = []
        for document in result['data']:
            for entry in _convert_mongo_linkset_to_v3(document) or []:
                line = {
                    'anchor': entry.get('anchor'),
                    'itemDescription': entry.get('itemDescription', ''),
                    'defaultLinktype': entry.get('defaultLinktype'),
                    'linkCount': len(entry.get('links') or []),
                }
                if entry.get('qualifiers'):
                    line['qualifiers'] = entry['qualifiers']
                if entry.get('informativeQualifiers'):
                    line['informativeQualifiers'] = entry['informativeQualifiers']
                if include_links:
                    line['links'] = entry.get('links') or []
                summary.append(line)
        summary.sort(key=lambda line: (line['anchor'] or '', json.dumps(line.get('qualifiers', []))))
        return {"response_status": 200, "data": summary}

    except Exception as e:
        logger.warning('Error building the summary: %s', e)
        return {"response_status": 500, "error": "Internal Server Error"}


def read_index() -> dict[str, Any]:
    try:
        # get the document index from the database
        result = data_entry_db.read_index()

        if result['response_status'] == 200:
            # the anchors of the document ids (the first '_' only: a value keeps its own '_', ADR 0049)
            result['data'] = [document_id_to_anchor(item) for item in result['data']]

        return result

    except Exception as e:
        return {"response_status": 500, "error": "Internal Server Error"}


def _find_matching_link(existing_links: list[dict[str, Any]], new_link: dict[str, Any]) -> int | None:
    """
    Find the index of an existing link that matches new_link by the
    uniqueness key (linktype, hreflang, context).
    Returns the index or None.
    """
    new_linktype = new_link.get('linktype', '')
    new_hreflang = sorted(new_link.get('hreflang', []))
    new_context = sorted(new_link.get('context', []))

    for i, existing in enumerate(existing_links):
        if (existing.get('linktype', '') == new_linktype and
                sorted(existing.get('hreflang', [])) == new_hreflang and
                sorted(existing.get('context', [])) == new_context):
            return i

    return None


def _merged_entry(db_doc: dict[str, Any], existing_entry: dict[str, Any], new_entry: dict[str, Any]) -> dict[str, Any]:
    """
    A stored record (one data entry of db_doc) with the links of new_entry, a data entry of the same qualifiers,
    merged as update_document merges them: by (linktype, hreflang, context), matching links updated, others added.
    The item description is new_entry's; the key's default link type stays db_doc's.
    """
    existing_v3 = _convert_mongo_linkset_to_v3({**db_doc, 'data': [existing_entry]})[0]
    new_v3 = _convert_mongo_linkset_to_v3({**db_doc, 'data': [new_entry]})[0]
    for new_link in new_v3['links']:
        idx = _find_matching_link(existing_v3['links'], new_link)
        if idx is not None:
            existing_v3['links'][idx].update(new_link)
        else:
            existing_v3['links'].append(new_link)
    existing_v3['itemDescription'] = new_v3['itemDescription'] or existing_v3['itemDescription']
    return _author_db_linkset_document(existing_v3)['data']['data'][0]


def _matched_record_index(v3_list: list[dict[str, Any]], qualifiers: list[dict[str, str]]) -> int | None:
    """
    The index of the record (v3 item) of a document whose qualifiers are the given ones, or None.
    Without qualifiers this is the key's own record, not the first record of the document.
    """
    for i, v3_item in enumerate(v3_list):
        if _do_qualifiers_match(v3_item.get('qualifiers', []), qualifiers):
            return i
    return None


def _record_not_found(document_id: str, qualifiers: list[dict[str, str]]) -> dict[str, Any]:
    path = ''.join(f'/{ai}/{value}' for item in qualifiers or [] if isinstance(item, dict) for ai, value in item.items())
    return {"response_status": 404, "error": f"Record not found: {document_id}{path or ' (no qualifiers)'}"}


def remove_links_problem(data: dict[str, Any]) -> str | None:
    """Why a PUT's 'removeLinks' (ADR 0059) cannot be taken, or None: a list of links named by linktype (a string),
    hreflang and context (lists of strings, optional), none of them also among the 'links' the PUT sends."""
    if 'removeLinks' not in data:
        return None
    named = data['removeLinks']
    if not isinstance(named, list) or not all(
            isinstance(link, dict) and isinstance(link.get('linktype'), str) and link['linktype']
            and all(isinstance(link.get(field, []), list) and all(isinstance(v, str) for v in link.get(field, []))
                    for field in ('hreflang', 'context'))
            for link in named):
        return ("'removeLinks' is a list of the links to remove, each named by its 'linktype' and, when it has "
                "them, its 'hreflang' and 'context' lists")
    sent = data.get('links') if isinstance(data.get('links'), list) else []
    if any(isinstance(link, dict) and _find_matching_link(sent, link) is not None for link in named):
        return "A link cannot be both sent in 'links' and named in 'removeLinks'"
    return None


def update_document(document_id: str, data: dict[str, Any],
                    precondition: Precondition | None = None) -> tuple[dict[str, Any], int]:
    """
    Idempotent update of an existing document.
    - Returns 404 if the document does not exist, or has no record with the payload's qualifiers.
    - Preserves fields not present in the payload.
    - Merges links: matches by (linktype, hreflang, context).
      Matching links are updated; unmatched links are added.
    - Removes, in the same write, the links named in 'removeLinks' (ADR 0059; matched the same way, one not found
      ignored), so a save that adds and removes links is never half applied; the answer counts them
      ('removedLinks'). A record left without links is refused with 400.
    - With preconditions (If-Match, If-None-Match: ADR 0058), 412 when the record is not the one they name; the
      answer gives the record's new revision.
    """
    problem = remove_links_problem(data)
    if problem:
        return {"response_status": 400, "error": problem}, 400

    def change(existing_db_doc):
        # 1. The existing document, read by _write_document
        if existing_db_doc is None:
            _require(precondition, None)
            raise _Refused({"response_status": 404, "error": f"Document not found: {document_id}"}, 404)

        # 2. Convert existing DB document to v3 format
        existing_v3_list = _convert_mongo_linkset_to_v3(existing_db_doc)
        if not existing_v3_list:
            raise _Refused({"response_status": 500, "error": "Failed to convert existing document"}, 500)

        # 3. Find the matching v3 item by qualifiers (default: no qualifiers); none is a 404, not the first record
        matched_idx = _matched_record_index(existing_v3_list, data.get('qualifiers', []))
        _require(precondition, None if matched_idx is None else existing_v3_list[matched_idx])
        if matched_idx is None:
            raise _Refused(_record_not_found(document_id, data.get('qualifiers', [])), 404)

        matched_v3 = existing_v3_list[matched_idx]

        # The targets sent: the rule of every write (ADR 0048), those already in the document kept as they are
        problem = target_problem(data, target_rule.document_hrefs(existing_db_doc))
        if problem:
            raise _Refused({"response_status": 400, "error": problem}, 400)

        # 4. Merge top-level scalar fields (preserve if absent from payload)
        for field in ['itemDescription', 'defaultLinktype', 'informativeQualifiers']:
            if field in data:
                matched_v3[field] = data[field]
        problem = registration_problem(matched_v3) or value_problem(matched_v3)
        if problem:
            raise _Refused({"response_status": 400, "error": problem}, 400)

        # 5. Merge links
        if 'links' in data:
            existing_links = matched_v3.get('links', [])
            for new_link in copy.deepcopy(data['links']):
                idx = _find_matching_link(existing_links, new_link)
                if idx is not None:
                    existing_links[idx].update(new_link)
                else:
                    existing_links.append(new_link)
            matched_v3['links'] = existing_links

        # 5a. Remove the links named, in this same write (ADR 0059): the official way was a second call, a DELETE of
        # links, so a failure between the two left the new links saved and the old ones in place
        removed_count = None
        if 'removeLinks' in data:
            existing_links = matched_v3.get('links', [])
            removed_count = 0
            for link_to_remove in data['removeLinks']:
                idx = _find_matching_link(existing_links, link_to_remove)
                if idx is not None:
                    existing_links.pop(idx)
                    removed_count += 1
            if not existing_links:
                raise _Refused({"response_status": 400,
                                "error": "A record keeps at least one link: 'removeLinks' names all of them"}, 400)
            matched_v3['links'] = existing_links

        # 6. Convert merged v3 item back to DB format
        authored_result = _author_db_linkset_document(matched_v3)
        if authored_result['response_status'] != 200:
            raise _Refused(authored_result, authored_result['response_status'])

        new_data_entry = authored_result['data']['data'][0]

        # 7. Replace only the matched data entry; preserve other entries
        existing_db_doc['data'][matched_idx] = new_data_entry

        # Update top-level defaultLinktype if payload changed it
        if 'defaultLinktype' in data:
            existing_db_doc['defaultLinktype'] = data['defaultLinktype']

        new_revision = revision.of(_entry_v3(existing_db_doc, matched_idx))
        answer = {"entry": document_id, "revision": new_revision}
        if removed_count is not None:
            answer["removedLinks"] = removed_count
        return existing_db_doc, lambda result: ({**answer, "result": result}, 200)

    try:
        # 8. Persist, provided nobody changed the document in between (ADR 0027)
        return _write_document(document_id, change)

    except Exception:
        logger.error('update_document: Error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}, 500


def delete_links(document_id: str, data: dict[str, Any],
                 precondition: Precondition | None = None) -> tuple[dict[str, Any], int]:
    """
    Remove specific links from an existing document.
    Links are matched by the uniqueness key (linktype, hreflang, context).
    Returns 404 if the document does not exist, or has no record with the payload's qualifiers.
    Returns 404 if none of the requested links were found in the document.
    With preconditions (ADR 0058), 412 when the record is not the one they name; the answer gives its new revision.
    """
    def change(existing_db_doc):
        # 1. The existing document, read by _write_document
        if existing_db_doc is None:
            _require(precondition, None)
            raise _Refused({"response_status": 404, "error": f"Document not found: {document_id}"}, 404)

        # 2. Convert to v3
        existing_v3_list = _convert_mongo_linkset_to_v3(existing_db_doc)
        if not existing_v3_list:
            raise _Refused({"response_status": 500, "error": "Failed to convert existing document"}, 500)

        # 3. Find matching v3 item by qualifiers; none is a 404, not the first record
        matched_idx = _matched_record_index(existing_v3_list, data.get('qualifiers', []))
        _require(precondition, None if matched_idx is None else existing_v3_list[matched_idx])
        if matched_idx is None:
            raise _Refused(_record_not_found(document_id, data.get('qualifiers', [])), 404)

        matched_v3 = existing_v3_list[matched_idx]

        # 4. Remove matching links
        existing_links = matched_v3.get('links', [])
        removed_count = 0
        if 'links' in data:
            for link_to_remove in data['links']:
                idx = _find_matching_link(existing_links, link_to_remove)
                if idx is not None:
                    existing_links.pop(idx)
                    removed_count += 1

        if removed_count == 0:
            raise _Refused({"response_status": 404, "error": "No matching links found to delete"}, 404)

        matched_v3['links'] = existing_links

        # 5. Convert merged v3 back to DB format
        authored_result = _author_db_linkset_document(matched_v3)
        if authored_result['response_status'] != 200:
            raise _Refused(authored_result, authored_result['response_status'])

        new_data_entry = authored_result['data']['data'][0]

        # 6. Replace the matched data entry in the existing DB document
        existing_db_doc['data'][matched_idx] = new_data_entry

        new_revision = revision.of(_entry_v3(existing_db_doc, matched_idx))
        return existing_db_doc, lambda result: ({"entry": document_id, "removed": removed_count, "result": result,
                                                 "revision": new_revision}, 200)

    try:
        # 7. Persist, provided nobody changed the document in between (ADR 0027)
        return _write_document(document_id, change)

    except Exception:
        logger.error('delete_links: Error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}, 500


def delete_record(document_id: str, qualifiers: list[dict[str, str]],
                  precondition: Precondition | None = None) -> tuple[dict[str, Any], int]:
    """
    Removes one record (the data entry with these qualifiers; none is the key's own record) from a document, keeping
    the document's other records, in one atomic write of the document (ADR 0023): the document is replaced without the
    record, or deleted when it was the last one. The official API deleted whole documents only, so its callers deleted
    the key and wrote the other records back, leaving the key without any record between the two calls, or for good
    when the second one failed. A document changed by another writer between the read and the write is read again
    (_write_document). Returns 404 when the document, or a record with these qualifiers, does not exist; with
    preconditions (ADR 0058), 412 when the record is not the one they name.
    """
    def change(document):
        if document is None:
            _require(precondition, None)
            raise _Refused({"response_status": 404, "error": f"Document not found: {document_id}"}, 404)
        entries = document.get('data') or []
        matched_idx = next((i for i, entry in enumerate(entries)
                            if _do_qualifiers_match(entry.get('qualifiers') or [], qualifiers)), None)
        _require(precondition, _entry_v3(document, matched_idx))
        if matched_idx is None:
            raise _Refused(_record_not_found(document_id, qualifiers), 404)
        remaining = {**document, 'data': entries[:matched_idx] + entries[matched_idx + 1:]}
        return remaining, lambda result: ({"entry": document_id, "removed": 1, "remaining": len(remaining['data']),
                                           "result": result, "revision": None}, 200)

    try:
        return _write_document(document_id, change)

    except Exception:
        logger.error('delete_record: Error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}, 500


def delete_document(anchor: str) -> dict[str, Any]:
    try:
        result = data_entry_db.delete_document(anchor)
        return result

    except Exception as e:
        return {"response_status": 500, "error": "Internal Server Error"}
