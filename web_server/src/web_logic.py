import functools
import json
import logging
import math
import os
import re
import select
import subprocess  # nosec B404  # the toolkit's scripts only: an argument list, no shell
import threading
import time
from typing import Any
from urllib.parse import quote, unquote

from flask import has_request_context, request

import db_budget
import domains

import gs1_syntax
import resolution
import web_db

logger = logging.getLogger(__name__)

# A failure is answered with a fixed text; the exception and its traceback go to the resolver's log (finding U-006;
# Documentation/adr/0050-error-answers.md). The official code answered "Unexpected error occurred. Details: " + str(e)
# and the like. An answer made from an exception carries "# own message" when its text is this code's own.
INTERNAL_ERROR = "Internal server error: see the resolver's log"

# The records' database could not be read (web_db answered 5xx): 503 with Retry-After, the page that asks to try again,
# never the answer for a code nobody registered and never the resolver of last resort (finding F-031;
# Documentation/adr/0051-records-unavailable.md). The official code read web_db's 500 like its 404: during an outage
# every scan was "no information registered", counted as an unknown code and sent to the resolver of last resort.
RECORDS_UNAVAILABLE = "The resolver cannot read its records at the moment: try again later"


def records_retry_after() -> str:
    """Retry-After of that 503: the request's time budget for the database in whole seconds (finding F-032,
    Documentation/adr/0052-database-time-budget.md), as long as the request has already waited for it."""
    return str(max(1, math.ceil(db_budget.seconds())))


class RecordsUnavailable(Exception):
    """web_db could not read the records' database (it logged the cause): the resolver answers 503 (try again)."""


def _read(anchor: str) -> dict[str, Any]:
    """web_db.read_document(), its answer when the database answered (200, or 404 for no document); RecordsUnavailable
    when it could not be read (5xx), so that no caller takes an outage for a missing document."""
    result = web_db.read_document(anchor)
    if result.get('response_status', 500) >= 500:
        raise RecordsUnavailable(anchor)
    return result

# Pattern for validating GS1 Digital Link path segments (AI codes + values).
# Allows alphanumeric characters, hyphens, dots, underscores, percent-encoded bytes, and parentheses;
# also '?', '=' and '&' for the query string of a GS1 Digital Link decoded from an EPC binary string.
_SAFE_GS1_PATTERN = re.compile(r'^[A-Za-z0-9\-._~%()/:+?=&]+$')


def _validate_gs1_input(value: str) -> str:
    """Reject values containing shell-special or unexpected characters before passing to subprocess."""
    if not _SAFE_GS1_PATTERN.match(value):
        raise ValueError(f"Invalid characters in GS1 input: {value!r}")
    return value


# The GS1 Digital Link Toolkit and its Node.js process (U-002; deliberate change to the official code, which started a
# process for every one-segment path, whatever it held, and waited for it without a time limit: a request for
# /favicon.ico or /wp-login.php cost a Node.js start-up, tens of milliseconds of CPU, and a stuck process held its
# server thread for ever; Documentation/adr/0047-toolkit-processes.md).
NODE_PATH = "/usr/bin/node"
TOOLKIT_DIR = "/app/gs1-digitallink-toolkit"
TOOLKIT_SERVER = "toolkit-server.js"
# A compressed GS1 Digital Link is one path segment in the URI-safe base64 alphabet (URI Syntax 1.7, section 6):
# anything else is refused without asking Node.js. The shortest key compresses to 7 characters; the bound above
# is far beyond any GS1 Digital Link and below what the proxies let through.
COMPRESSED_DL = re.compile(r'[A-Za-z0-9_-]{4,1024}')
# At most TOOLKIT_PROCESSES Node.js processes in each server process (gunicorn's WEB_CONCURRENCY of them, 8 threads
# each). Each is started once and kept (toolkit-server.js: the toolkit loaded once, one request at a time as a line of
# JSON; ADR 0047 §2.7, residual (1) of U-002), so a request costs the toolkit's own work, well under a millisecond,
# not a Node.js start-up. A request waits up to TOOLKIT_WAIT seconds for a free process; one that has not answered
# after TOOLKIT_TIMEOUT seconds is killed (the next request starts another); either way the answer is 503 with
# Retry-After. A process is replaced after TOOLKIT_REQUESTS requests, so that nothing it keeps grows for ever.
# The first three are settings since ADR 0047 §2.8 (residual (2) of U-002): RESOLVER_TOOLKIT_PROCESSES (1 to 16),
# RESOLVER_TOOLKIT_WAIT_MS (50 to 10,000) and RESOLVER_TOOLKIT_TIMEOUT_MS (500 to 30,000), whole numbers in .env; a
# value outside them, or not a number, keeps the default and create_app() warns (TOOLKIT_INVALID).
TOOLKIT_SETTINGS = {'RESOLVER_TOOLKIT_PROCESSES': (2, 1, 16), 'RESOLVER_TOOLKIT_WAIT_MS': (1000, 50, 10000),
                    'RESOLVER_TOOLKIT_TIMEOUT_MS': (3000, 500, 30000)}


def _toolkit_setting(name: str) -> tuple[int, bool]:
    """(the setting's value, or its default; whether it was set but not usable)."""
    default, low, high = TOOLKIT_SETTINGS[name]
    raw = os.environ.get(name, '').strip()
    if not raw:
        return default, False
    try:
        value = int(raw)
    except ValueError:
        return default, True
    return (value, False) if low <= value <= high else (default, True)


TOOLKIT_INVALID = [name for name in TOOLKIT_SETTINGS if _toolkit_setting(name)[1]]
TOOLKIT_PROCESSES = _toolkit_setting('RESOLVER_TOOLKIT_PROCESSES')[0]
TOOLKIT_WAIT = _toolkit_setting('RESOLVER_TOOLKIT_WAIT_MS')[0] / 1000
TOOLKIT_TIMEOUT = _toolkit_setting('RESOLVER_TOOLKIT_TIMEOUT_MS')[0] / 1000
TOOLKIT_REQUESTS = 10000
_toolkit_slots = threading.BoundedSemaphore(TOOLKIT_PROCESSES)
_toolkit_idle: list["_ToolkitProcess"] = []          # started processes no request is using
_toolkit_idle_lock = threading.Lock()


class ToolkitBusy(Exception):
    """No Node.js process was free, or answered, in time: the resolver answers 503 (try again)."""


class _ToolkitProcess:
    """One toolkit-server.js process and the answers it has given."""

    def __init__(self) -> None:
        self.process = subprocess.Popen([NODE_PATH, os.path.join(TOOLKIT_DIR, TOOLKIT_SERVER)],  # nosec B603  # fixed program and script, no shell
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.answered = 0
        self._pending = b''

    def ask(self, request: dict, timeout: float) -> dict:
        """Sends one request and reads its answer; ToolkitBusy (and the process killed) when it does not come in time
        or is not an answer."""
        deadline = time.monotonic() + timeout
        try:
            self.process.stdin.write(json.dumps(request).encode() + b'\n')
            self.process.stdin.flush()
            fd = self.process.stdout.fileno()
            while b'\n' not in self._pending:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([fd], [], [], left)[0]:
                    raise ToolkitBusy(f'{TOOLKIT_SERVER} gave no answer within {timeout} s: killed')
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise ToolkitBusy(f'{TOOLKIT_SERVER} ended (status {self.process.poll()})')
                self._pending += chunk
            line, _, self._pending = self._pending.partition(b'\n')
            answer = json.loads(line)
            if not isinstance(answer, dict):
                raise ValueError('not an object')
        except (OSError, ValueError) as exc:
            self.stop()
            # log only: every caller logs a ToolkitBusy and answers a fixed text (web_namespace._unavailable())
            raise ToolkitBusy(f'{TOOLKIT_SERVER} failed: {exc}') from exc
        except ToolkitBusy:
            self.stop()
            raise
        self.answered += 1
        return answer

    def alive(self) -> bool:
        return self.process.poll() is None and self.answered < TOOLKIT_REQUESTS

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass


def _ask_toolkit(op: str, arg: str) -> tuple[bool, Any]:
    """One request to a toolkit process, within the limits above: (True, the result) or (False, the toolkit's or the
    engine's error text, which is logged, never sent to the client)."""
    if not _toolkit_slots.acquire(timeout=TOOLKIT_WAIT):
        raise ToolkitBusy(f'no free Node.js process within {TOOLKIT_WAIT} s')
    try:
        with _toolkit_idle_lock:
            worker = _toolkit_idle.pop() if _toolkit_idle else None
        if worker is None or not worker.alive():
            if worker is not None:
                worker.stop()
            try:
                worker = _ToolkitProcess()
            except OSError as exc:
                # log only: every caller logs a ToolkitBusy and answers a fixed text (web_namespace._unavailable())
                raise ToolkitBusy(f'Node.js could not be started: {exc}') from exc
        answer = worker.ask({'op': op, 'arg': arg}, TOOLKIT_TIMEOUT)
        with _toolkit_idle_lock:
            _toolkit_idle.append(worker)
        return bool(answer.get('ok')), answer.get('result') if answer.get('ok') else str(answer.get('error'))
    finally:
        _toolkit_slots.release()


def _call_gs1_toolkit(ai_data_string: str) -> bool:
    """
    This function calls the GS1 Digital Link Toolkit to validate the syntax of a GS1 Digital Link URL.
    The GS1 Barcode Syntax Engine answers in this process when its library is installed (gs1_syntax.py: a Node.js
    process for every resolution made the resolver CPU-bound); a toolkit process is asked only when it is not.
    :param ai_data_string:
    :return:
    """
    _validate_gs1_input(ai_data_string)
    verdict = gs1_syntax.check(ai_data_string)
    if verdict is not None:
        return verdict
    ok, detail = _ask_toolkit("check", ai_data_string)

    if not ok:
        logger.warning("_call_gs1_toolkit error: %s", detail)
        return False

    return True


def uncompress_gs1_digital_link(compressed_link: str) -> dict[str, Any]:
    """
    This function checks if the AI data string is a compressed GS1 Digital link.
    The only library that does this id the GS1 Digital Link Toolkit GS1DigitalLinkToolkit.js
    A segment that cannot be a compressed GS1 Digital Link (COMPRESSED_DL) is refused without Node.js, and the answers
    for recent segments are kept: the same code scanned again does not ask the toolkit again.
    :param compressed_link: The compressed link to check
    :return: The uncompressed GS1 Digital Link if the AI data string is compressed, otherwise a failure message.
    """
    if not COMPRESSED_DL.fullmatch(compressed_link):
        return {'SUCCESS': False, 'error': 'Not a GS1 Digital Link'}
    return json.loads(_uncompressed(compressed_link))


@functools.lru_cache(maxsize=4096)
def _uncompressed(compressed_link: str) -> str:
    """The toolkit's answer for a compressed GS1 Digital Link, as JSON text (kept per process; ToolkitBusy is not)."""
    ok, result = _ask_toolkit("uncompress", compressed_link)

    if not ok:
        logger.warning("uncompress_gs1_digital_link error: %s", result)
        return json.dumps({'SUCCESS': False, 'error': 'Not a GS1 Digital Link'})

    logger.debug('Decompression: %s', result)
    return json.dumps(result)


def compress_gs1_digital_link(uncompressed_link: str) -> dict[str, Any]:
    """
    This function compresses a GS1 Digital Link URL.
    The only library that does this id the GS1 Digital Link Toolkit GS1DigitalLinkToolkit.js
    :param uncompressed_link: The uncompressed link to compress
    :return: The compressed GS1 Digital Link URL if successful, otherwise a failure message.
    """
    _validate_gs1_input(uncompressed_link)
    ok, result = _ask_toolkit("compress", uncompressed_link)

    if not ok:
        logger.warning("compress_gs1_digital_link error: %s", result)
        return {'result': False, 'error': result}

    return result


def _encode(value: str) -> str:
    """A path segment value, percent-encoded (every reserved character, '/' included)."""
    return quote(value, safe='')


def _substituted(node: Any, replacements: list[tuple[str, str]], key: str | None = None) -> Any:
    """A copy of a stored structure (a linkset, a document) with its template variables ({lotnumber}, {0}) replaced by the
    request's values, string by string: in an address (an "href") the value goes in percent-encoded, every reserved
    character included, so that it stays one piece of data inside the address registered; elsewhere (a title) as it
    is. The official code replaced them in the structure dumped to JSON and parsed it again, so a value with quotes
    could add or replace members — the target's host among them."""
    if isinstance(node, dict):
        return {k: _substituted(v, replacements, k) for k, v in node.items()}
    if isinstance(node, list):
        return [_substituted(v, replacements, key) for v in node]
    if isinstance(node, str):
        for template, value in replacements:
            if template in node:
                node = node.replace(template, _encode(value) if key == 'href' else value)
    return node


def _encoded_identifier(identifier: str) -> str:
    """'/AI/value' with the value percent-encoded. Only the leading slash goes: a '/' at the end of the value is part of
    it (a %2F in the request), and the syntax check must see the value the record is looked up with (finding F-036)."""
    ai, _, value = identifier.lstrip('/').partition('/')
    return f'/{ai}/{_encode(value)}'


def _test_gs1_digital_link_syntax(url: str) -> bool:
    """
    Tests the path of a GS1 Digital Link (e.g. /01/09506000134352/10/A%2FB, values percent-encoded) with the
    GS1 Barcode Syntax Engine's own GS1 Digital Link parser, which checks what an element string cannot:
    the qualifiers of the key and their order (URI Syntax 1.7, section 4.9) and that no data attribute is in
    the path (section 4.10), besides lengths, character sets and check digits (GS1-Conformant Resolver
    1.2.1, section 2.4, tests 1 to 5). The domain is irrelevant to the check.
    """

    try:
        if url.count('/') < 2:
            return False
        return _call_gs1_toolkit('https://id.gs1.org' + url)

    except ToolkitBusy:
        raise                                       # 503, not 400: the link may well be valid
    except IndexError as e:
        logger.warning("URL is missing expected segments: %s", e)
        return False
    except KeyError as e:
        logger.warning("KeyError in _call_gs1_toolkit: %s", e)
        return False
    except Exception as e:
        logger.warning("Unexpected error in _test_gs1_digital_link_syntax: %s", e)
        return False


# The official _match_*() helpers and _get_appropriate_linktype_docs_list() were replaced by choose_links()
# (below): they failed on links without a media type and answered 300 where the standard expects the default.


def _do_qualifiers_match(qualifier_path: str | None, doc_qualifiers: list[dict[str, str]]) -> tuple[bool, list[dict[str, str]] | None]:
    """
    Checks if there is a match between the qualifier path and the document qualifiers.
    If the document qualifiers include template variables, this function replaces them
    with their actual values from the qualifier path.

    qualifiers are lists in the document with up to three sets of AI codes and values:
          [{'aiCode1': 'aiValue1'}, {'aiCode2': 'value2'}, {'aiCode3': 'value3'}
     They may be in a different order, so we need to check for a match with the qualifier path

    :param qualifier_path: A qualifier path to be checked for a match.
    :param doc_qualifiers: Document qualifiers that may include template variables.

    :return: A tuple where the first value indicates if a match is found
             (True if a match found, False otherwise), and the second value is a
             list of dictionaries containing the template variables replaced with
             their matching actual values, if any. Returns False and None if no match found.
    """
    try:
        # Handle the case where qualifier_path is None or empty
        if qualifier_path is None or qualifier_path == '/':
            # Return True only if doc_qualifiers is also empty
            return len(doc_qualifiers) == 0, []

        # Initialize the list to store template variables
        template_variable_list = []

        # Initialize the list to store qualifiers path
        qualifiers_path_list = []

        # Split the qualifier path into parts
        qualifier_path_parts = qualifier_path.split('/')

        # Iterate through qualifier path parts and construct the qualifiers path list
        for i in range(1, len(qualifier_path_parts), 2):
            qualifiers_path_list.append({qualifier_path_parts[i]: qualifier_path_parts[i + 1]})

        # Iterate through each doc qualifier
        for doc_qualifier in doc_qualifiers:
            # Process each key-value pair in the doc qualifier
            for key, value in doc_qualifier.items():
                # Check if the value is a template variable
                if value[0] == '{' and value[-1] == '}':
                    template_variable = value
                    # If the template variable is found in the qualifiers path list, replace it with the actual value
                    for qualifier_path_item in qualifiers_path_list:
                        if key in qualifier_path_item:
                            template_variable_list.append(
                                {
                                    'template_variable': template_variable,
                                    'value': qualifier_path_item[key]
                                })
                            doc_qualifier[key] = qualifier_path_item[key]

        # Check if qualifiers in the path list have a match in document qualifiers. If not, return False
        # Importantly, we return true if ANY qualifier in the path list is in the document qualifiers.
        # In resolver 1.x and 2.x, ALL qualifiers in the path list must be in the document qualifiers.
        no_qualifiers_match = True
        for qualifier_path_item in qualifiers_path_list:
            if qualifier_path_item in doc_qualifiers:
                no_qualifiers_match = False
                break

        if no_qualifiers_match:
            return False, None

        # If no issues encountered above, return True along with the template variable list
        return True, template_variable_list

    except KeyError as e:
        logger.warning('_do_qualifiers_match KeyError: %s', e)
        return False, ["KeyError occurred"]
    except TypeError as e:
        logger.warning('_do_qualifiers_match TypeError: %s', e)
        return False, ["TypeError occurred. Expected list or dictionary-like object"]
    except Exception:
        logger.warning('_do_qualifiers_match error', exc_info=True)
        return False, [INTERNAL_ERROR]


def public_root() -> str:
    """https:// and the name the request was made on (domains.public_name()), in front of the GS1 paths of the
    addresses the resolver writes about it: the installation's FQDN outside a request or when the proxy named no
    host."""
    name = domains.public_name(request.environ) if has_request_context() else None
    return f"https://{name or os.getenv('FQDN', 'set-domain-name-in-env-variable-FQDN.com')}"


def _author_link_header_with_pointer_to_linkset(linkset: list[dict[str, Any]]) -> str:
    """
    This function creates a Link header with a pointer to the linkset.
    This a change from previous versions of the GS1 Resolver Standard that tries to out all relevant links from
    the linkset into the Link header. This is not practical for large linksets and can overwhelm some web clients
    with the header size! This function replaces _author_compact_links_for_link_header(linkset) which did this.
    Example: Link: <{current URL, minus query string, + linkType=linkset>; rel="application/linkset"; type="application/linkset"; title="Linkset for {identifiers}"
    :param linkset (list): The input JSON data - to make this function backwards-compatible with _author_compact_links_for_link_header()
    :return: The Link header with a pointer to the linkset.
    """
    identifiers = linkset[0].get("anchor")
    return f'<{public_root()}{identifiers}?linkType=linkset>; rel="linkset"; type="application/linkset+json"; title="Linkset for {identifiers}"'



def _process_serialised_identifier(identifier: str) -> dict[str, Any] | None:
    """
    Processes the serialised component of the identifier using binary search to find
    the longest prefix that matches a database document with template variables.

    Uses binary search over the identifier length to minimise DB calls (O(log n) instead of O(n)).
    After finding the boundary between found/not-found, it scans downward from the longest
    match to find one with template variables {0} or {1}.

    :param identifier: The identifier portion of the digital link .e.g. '/8004/0950600013430000001'
    :return: The wanted_db_document with the serialised component processed, or None if no match found.
    """
    min_len = 12
    max_len = len(identifier) - 1

    if max_len <= min_len:
        return None

    # Binary search: find the longest prefix that exists in the DB
    longest_found = -1
    lo, hi = min_len + 1, max_len
    while lo <= hi:
        mid = (lo + hi) // 2
        result = _read(identifier[:mid])
        if result['response_status'] == 200:
            longest_found = mid
            lo = mid + 1  # try longer
        else:
            hi = mid - 1  # try shorter

    if longest_found == -1:
        return None

    # From the longest found match, scan downward looking for template variables
    for i in range(longest_found, min_len, -1):
        wanted_db_document = _read(identifier[:i])
        if wanted_db_document['response_status'] != 200:
            continue

        wanted_json = json.dumps(wanted_db_document['data'])

        if '{0}' not in wanted_json and '{1}' not in wanted_json:
            continue

        # Extract the matched value and the remainder
        ai_value = identifier[:i].split('/')[2]
        ai_partial_value = identifier.split('/')[2].replace(ai_value, '')

        # Replace template variables with actual values, in the structure (never in its JSON text)
        wanted_db_document['data'] = _substituted(wanted_db_document['data'],
                                                  [('{0}', ai_value), ('{1}', ai_partial_value)])
        return wanted_db_document

    return None


def _validate_and_fetch_document(identifier: str, qualifier_path: str | None, doc_id: str) -> dict[str, Any]:
    """
    searches for a partial identifier match and returns the wanted_db_document if found.
    If not found, it will return the same wanted_db_document as before.

    :param identifier: The identifier portion of the digital link (e.g., '01/09550001563533')
    :param qualifier_path: The qualifier path of the digital link, if any (e.g., '/22/455') only used to validate syntax
    :param doc_id: The document ID to look up in the database.
    :return: the wanted_db_document from trying to read the document with the given doc_id
             from the database - or an error message if the document is not found (404, _outcome "unknown"),
             or 503 (RECORDS_UNAVAILABLE) when the database could not be read (finding F-031).
    """
    try:
        # Concatenate the identifiers and qualifier_path to form the complete digital link
        digital_link = _encoded_identifier(identifier) + (qualifier_path if qualifier_path is not None else '')

        # Check if the digital link has valid syntax.
        dl_test_result = _test_gs1_digital_link_syntax(digital_link)

        # If the link syntax is invalid, return an error dictionary along with a `None` wanted_db_document.
        if not dl_test_result:
            logger.debug('Invalid GS1 Digital Link Syntax')
            return {"response_status": 400, "error": f"Invalid GS1 Digital Link syntax: {digital_link}"}

        # If the link syntax is valid, attempt to fetch the corresponding document from the database.
        logger.debug('identifier: %s', identifier)
        wanted_db_document = _read(doc_id)

        if wanted_db_document['response_status'] == 200:
            # document found - there is nothing more we need to do here.
            return wanted_db_document

        # If we are being asked to search for GIAIs (8004), GRAIs (8003) or SSCCs (00) then an exact match may not
        # be immediately available as these are serialised identifiers.
        # _process_serialised_component() will search for a partial match and return
        # the wanted_db_document if found. If not found, it will return the same wanted_db_document as before.
        # If you wish you can add other AI codes to this list if you think you would like to apply the same
        # logic to them. For example, partial GTINs (01) might be useful. If so, just add their AI code with a
        # leading and trailing forward-slash to the 'prefixes' list below. e.g. adding GTIN:
        #     if any(identifier.startswith(prefix) for prefix in  = ['/8003/', '/8004/', '/00/', '/01/']):
        # We include both leading and trailing forward-slashes to ensure we are matching the AI code and not
        # a partial match of the AI value.
        if any(identifier.startswith(prefix) for prefix in ['/8003/', '/8004/', '/00/']):
            serialised_document = _process_serialised_identifier(identifier)
            if serialised_document is not None:
                return serialised_document

        # We have searched and there is no partial match that has template variables {0} or {1}
        # (_outcome: for the request log only, removed by web_namespace before answering; ADR 0006)
        return {"response_status": 404, "error": f"No document found for anchor: {doc_id}", "_outcome": "unknown"}

    except ToolkitBusy:
        raise
    except RecordsUnavailable:
        # web_db logged the cause; never a 404 'unknown' (finding F-031)
        return {"response_status": 503, "error": RECORDS_UNAVAILABLE}
    except ValueError as e:
        logger.warning('_validate_and_fetch_document ValueError: %s', e)
        return {"response_status": 400, "error": "Invalid identifiers or qualifier path"}

    except TypeError as e:
        logger.warning('_validate_and_fetch_document TypeError: %s', e)
        return {"response_status": 400, "error": "Invalid identifiers or qualifier path"}

    except Exception:
        logger.error('_validate_and_fetch_document error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}


def _replace_linkset_template_variables(linkset: list[dict[str, Any]], template_variables_list: list[dict[str, str]]) -> list[dict[str, Any]] | dict[str, Any]:
    """
    if template_variables_list is not empty, we need to replace the template variables in the linkset
    # with the actual values from the qualifier_path. Fortunately _do_qualifiers_match() has done the
    # hard work for us and we can now replace the template variables with the actual values.

    :param linkset: A dictionary that contains the linkset data.
    :param template_variables_list: A list of dictionaries that contain the template variables and their actual values.
    :return: The linkset dictionary with the template variables replaced with the actual values.
    """
    try:
        if len(template_variables_list) > 0:
            linkset = _substituted(linkset, [(t['template_variable'], t['value']) for t in template_variables_list])
        return linkset

    except (KeyError, TypeError, json.JSONDecodeError):
        logger.warning('replace_linkset_template_variables: the record\'s template could not be filled', exc_info=True)
        return {"response_status": 400, "error": "The record's template variables could not be replaced"}

    except Exception:
        logger.error('replace_linkset_template_variables error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}



# ---------------------------------------------------------------------------------------------------------------
# Helpers for the qualifier hierarchy, linkType normalisation and linkset anchors.
# ---------------------------------------------------------------------------------------------------------------
_GS1_VOC_PREFIXES = ('https://gs1.org/voc/', 'http://gs1.org/voc/',
                     'https://ref.gs1.org/voc/', 'http://ref.gs1.org/voc/', 'gs1:')

# Canonical order of key qualifiers in a GS1 Digital Link path (URI Syntax 1.7, section 4.9); anything else last
_QUALIFIER_ORDER = ['22', '10', '21', '235', '8011', '254', '7040', '8020', '8019']


def normalise_linktype(linktype: str | None) -> str | None:
    """
    Accepts a link type in any of the forms seen in practice and returns the bare vocabulary term:
    'instructions', 'gs1:instructions', 'https://gs1.org/voc/instructions' and 'https://ref.gs1.org/voc/instructions'.
    The keywords 'linkset' and 'all' are handled before this function (unprefixed, as on the GS1 Global resolver).
    """
    if linktype is None:
        return None
    value = linktype.strip()
    for prefix in _GS1_VOC_PREFIXES:
        if value.lower().startswith(prefix):
            return value[len(prefix):]
    return value


def _parse_qualifier_path(qualifier_path: str | None) -> list[dict[str, str]]:
    if not qualifier_path:
        return []
    parts = [p for p in qualifier_path.strip('/').split('/') if p != '']
    # values arrive percent-encoded (a batch may contain '/', see web_namespace._request_segments)
    return [{parts[i]: unquote(parts[i + 1])} for i in range(0, len(parts) - 1, 2)]


_UNIT_QUALIFIERS = {'21', '235'}   # qualifiers that identify a single unit of a GTIN or ITIP


def _entry_applies(path_qualifiers: list[dict[str, str]], doc_qualifiers: list[dict[str, str]]) -> tuple[bool, list[dict[str, str]]]:
    """
    A document entry applies to the request when ALL of its qualifiers are present in the path (template
    variables such as {0} match any value of the same AI). The GTIN entry (no qualifiers) therefore applies to
    any batch/serial, and a batch entry to any serial within that batch: this is the "walk up the tree"
    described in sections 2.5.9 and 2.5.10 of the GS1-Conformant Resolver Standard.
    """
    path_map = {k: v for q in path_qualifiers for k, v in q.items()}
    template_variables = []
    for doc_qualifier in doc_qualifiers:
        for key, value in doc_qualifier.items():
            if key not in path_map:
                return False, []
            if isinstance(value, str) and value.startswith('{') and value.endswith('}'):
                template_variables.append({'template_variable': value, 'value': path_map[key]})
            elif value != path_map[key]:
                return False, []
    return True, template_variables


def answering_match(path_qualifiers: list[dict[str, str]], doc_qualifiers: list[dict[str, str]]) -> str:
    """
    'exact' when the record that answers names every key qualifier of the request, or names the request's serial
    number (a unit's record covers its batch and variant: GS1-Conformant Resolver 1.2.1, section 2.5.9, rule 2);
    'walk-up' when a less specific record answers (sections 2.5.9 and 2.5.10). The record applies to the request
    (_entry_applies), so comparing the qualifiers' names is enough. ADR 0022, section 2.2.
    """
    asked = {k for q in path_qualifiers for k in q}
    named = {k for q in doc_qualifiers for k in q}
    if asked <= named or asked & named & _UNIT_QUALIFIERS:
        return 'exact'
    return 'walk-up'


def _qualifier_path_from(doc_qualifiers: list[dict[str, str]], template_variables: list[dict[str, str]]) -> str:
    values = {t['template_variable']: t['value'] for t in template_variables}
    pairs = []
    for q in doc_qualifiers:
        for k, v in q.items():
            pairs.append((k, values.get(v, v)))
    pairs.sort(key=lambda kv: _QUALIFIER_ORDER.index(kv[0]) if kv[0] in _QUALIFIER_ORDER else len(_QUALIFIER_ORDER))
    return ''.join(f'/{k}/{_encode(v)}' for k, v in pairs)


def _find_linktype_key(linkset_item: dict[str, Any], short_linktype: str) -> str | None:
    """Finds the link type key in the linkset case-insensitively (defaultlink == defaultLink)."""
    wanted = f'https://gs1.org/voc/{short_linktype}'.lower()
    for key in linkset_item:
        if key.lower() == wanted:
            return key
    return None


def _public_link(link: dict[str, Any]) -> dict[str, Any]:
    """Drops null values (e.g. type=None), which make the linkset fail the official schema, and "fwqs": the
    query string is always passed on (GS1-Conformant Resolver 1.2.1, section 2.12; the option to switch
    it off was removed in release 1.2.0), so the attribute of older records means nothing any more."""
    return {k: v for k, v in link.items()
            if v is not None and k != 'fwqs' and not (k == 'hreflang' and v == [])}


def language_ranges(accept_language: list[str] | None) -> list[str]:
    """Accept-Language as language ranges, most preferred first: q-values honoured, q=0 dropped, case folded."""
    ranges = []
    for position, entry in enumerate(accept_language or []):
        tag, *params = [part.strip() for part in entry.split(';')]
        weight = 1.0
        for param in params:
            if param.lower().startswith('q='):
                try:
                    weight = float(param[2:])
                except ValueError:
                    weight = 0.0
        if tag and weight > 0:
            ranges.append((-weight, position, tag.lower()))
    return [tag for _, _, tag in sorted(ranges)]


def _language_match(links: list[dict[str, Any]], ranges: list[str]) -> list[dict[str, Any]] | None:
    """
    The links that best serve the language preferences, or None (RFC 4647 lookup). For each range, most
    preferred first: the links in exactly that language ('pt-br' → pt-BR), then in a shorter form of it
    ('pt-br' → pt), then in a more specific one ('pt' → pt-BR). The first range served decides.
    """
    def tags(link: dict[str, Any]) -> list[str]:
        return [str(t).lower() for t in (link.get('hreflang') or []) if t]
    for wanted in ranges:
        if wanted == '*':
            return list(links)
        candidate = wanted
        while candidate:
            hit = [link for link in links if candidate in tags(link)]
            if hit:
                return hit
            candidate = candidate.rpartition('-')[0]
        hit = [link for link in links if any(tag.startswith(wanted + '-') for tag in tags(link))]
        if hit:
            return hit
    return None


def _media_type(link: dict[str, Any]) -> str:
    return str(link.get('type') or '').split(';')[0].strip().lower()


def choose_links(links: list[dict[str, Any]], ranges: list[str], context: str | None,
                 media_types: list[str] | None) -> tuple[list[dict[str, Any]], bool]:
    """
    Best match among links of one link type (GS1-Conformant Resolver 1.2.1, section 2.6.3, in the order it
    suggests: media type, then language, then context). Returns the remaining links and whether the request
    decided anything (a media type, language or context matched). Links with no media type, language or
    context are handled like any other: nothing here fails on missing attributes.
    """
    pool, decided = list(links), False
    wanted_types = {m.strip().lower() for m in (media_types or []) if m and '*' not in m}
    if wanted_types:
        hit = [link for link in pool if _media_type(link) in wanted_types]
        if hit and len(hit) < len(pool):
            pool, decided = hit, True
    by_language = _language_match(pool, ranges)
    if by_language:
        pool, decided = by_language, True
    else:
        neutral = [link for link in pool if not link.get('hreflang') or 'und' in link.get('hreflang')]
        if neutral:
            pool = neutral
    if context:
        hit = [link for link in pool if context in (link.get('context') or [])]
        if hit:
            pool, decided = hit, True
    return pool, decided


def _declared(link: dict[str, Any], field: str) -> list[str]:
    """The languages (hreflang, without 'und') or contexts a link declares, as a list."""
    values = link.get(field) or []
    if isinstance(values, str):
        values = [values]
    return [str(v) for v in values if v and not (field == 'hreflang' and str(v).lower() == 'und')]


def unserved(links: list[dict[str, Any]], ranges: list[str], context: str | None) -> list[str]:
    """
    Which of the request's preferences the links chosen do not serve (ADR 0028): 'language' when the request named
    languages, none of them '*', and every link chosen declares a language none of them matches; 'context' when the
    request named a context and every link chosen declares contexts other than it. A link that declares no language
    (or no context) serves every one: the organisation said nothing to the contrary.
    """
    found = []
    ranges = [r for r in ranges if r != 'und']        # no Accept-Language: 'und' (web_namespace)
    if links and ranges and '*' not in ranges and all(_declared(link, 'hreflang') for link in links) \
            and _language_match(links, ranges) is None:
        found.append('language')
    if links and context and all(_declared(link, 'context') and context not in _declared(link, 'context')
                                 for link in links):
        found.append('context')
    return found


def _described(item: dict[str, Any], default_linktype: str | None, link: dict[str, Any]) -> dict[str, Any]:
    """The default link with its languages and contexts: gs1:defaultLink is stored as href and title only, so the
    link of the key's default link type with the same target describes it (ADR 0028)."""
    if link.get('hreflang') or link.get('context'):
        return link
    for key in (_find_linktype_key(item, normalise_linktype(default_linktype) or ''),
                _find_linktype_key(item, 'defaultLinkMulti')):
        links = item.get(key) if key else None
        for candidate in (links if isinstance(links, list) else [links] if isinstance(links, dict) else []):
            if isinstance(candidate, dict) and candidate.get('href') == link.get('href'):
                return candidate
    return link


def with_default_multi(item: dict[str, Any], default_linktype: str | None) -> dict[str, Any]:
    """
    The linkset item with gs1:defaultLinkMulti (section 2.5.8) when its links of the key's default link type
    are several (language variants of the default target): the resolver chooses among them by the request's
    preferences and falls back to gs1:defaultLink, and the linkset declares them as the standard requires.
    """
    short = normalise_linktype(default_linktype)
    key = _find_linktype_key(item, short) if short else None
    links = item.get(key) if key else None
    multi_key = _find_linktype_key(item, 'defaultLinkMulti')
    if isinstance(links, list) and len(links) > 1:
        item = {k: v for k, v in item.items() if k != multi_key}
        item['https://gs1.org/voc/defaultLinkMulti'] = [dict(link) for link in links]
    elif multi_key and isinstance(item[multi_key], dict):
        # the data entry API stores one link with several languages as a single object
        item = dict(item)
        item[multi_key] = [item[multi_key]]
    return item


def _handle_link_type(linktype: str | None, default_linktype: str, linkset: list[dict[str, Any]], accept_language_list: list[str], context: str | None, media_types_list: list[str] | None,
                      linkset_requested: bool = False, offer_choice: bool = False) -> dict[str, Any]:
    """
    One level of the record: the response for the requested link type, or for no link type the default
    (GS1-Conformant Resolver 1.2.1, sections 2.6.1 to 2.6.3). 307 with the link, 300 with the links of that
    type when the request cannot decide among them, 404 when this level has nothing of that type.
    A 307 or 300 carries "_fallback" (ADR 0028): the preferences of the request its links do not serve. offer_choice
    (a browser): a safety-critical link type answered by a link that does not serve the request's language or
    context becomes a 300 offering every link of that type at this level, so that a person sees the choice.
    """
    try:
        result = _answer_link_type(linktype, default_linktype, linkset, accept_language_list, context,
                                   media_types_list, linkset_requested)
        if result.get('_fallback') and offer_choice and result['response_status'] == 307:
            answered = normalise_linktype(linktype) if linktype else normalise_linktype(default_linktype)
            item = with_default_multi(linkset[0], default_linktype)
            safety = resolution.safety_term(answered)        # in any case, as the link is found (finding F-039)
            key = _find_linktype_key(item, safety) if safety else None
            if key is None and safety and linktype is None:
                key = _find_linktype_key(item, 'defaultLinkMulti') or _find_linktype_key(item, 'defaultLink')
            if key:
                links = item[key] if isinstance(item[key], list) else [item[key]]
                return {"response_status": 300, "data": [link for link in links if isinstance(link, dict)],
                        "linktype_key": key, "_fallback": result['_fallback']}
        return result

    except Exception:
        logger.error('handle_link_type error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}


def _answer_link_type(linktype: str | None, default_linktype: str, linkset: list[dict[str, Any]],
                      accept_language_list: list[str], context: str | None, media_types_list: list[str] | None,
                      linkset_requested: bool = False) -> dict[str, Any]:
    """The answer of _handle_link_type() before the choice for a browser."""
    try:
        if linkset_requested or linktype in ['all', 'linkset']:
            return {"response_status": 200, "data": linkset}
        item = with_default_multi(linkset[0], default_linktype)
        ranges = language_ranges(accept_language_list)

        if linktype is None:
            # Section 2.6.3, steps 3 and 4: only gs1:defaultLinkMulti and gs1:defaultLink compete; a language
            # variant wins only when the request decides it, otherwise the default link answers (examples 5-7).
            default_key = _find_linktype_key(item, 'defaultLink')
            default_link = item.get(default_key) if default_key else None
            if isinstance(default_link, list):
                default_link = default_link[0] if default_link else None
            multi_key = _find_linktype_key(item, 'defaultLinkMulti')
            if multi_key:
                pool, decided = choose_links(item[multi_key], ranges, context, media_types_list)
                if decided and pool:
                    hrefs = [link.get('href') for link in pool]
                    chosen = default_link if default_link and default_link.get('href') in hrefs else pool[0]
                    return {"response_status": 307, "data": chosen,
                            "_fallback": unserved([_described(item, default_linktype, chosen)], ranges, context)}
            if not default_link:
                return {"response_status": 404, "error": "No default link at this level", "_outcome": "noLink"}
            return {"response_status": 307, "data": default_link,
                    "_fallback": unserved([_described(item, default_linktype, default_link)], ranges, context)}

        key = _find_linktype_key(item, normalise_linktype(linktype))
        if key is None:
            return {"response_status": 404, "error": f"Linktype not found in linkset: {linktype}", "_outcome": "noLink"}
        links = item[key] if isinstance(item[key], list) else [item[key]]
        pool, _ = choose_links([link for link in links if isinstance(link, dict)], ranges, context, media_types_list)
        if not pool:
            return {"response_status": 404, "error": f"No link found for linktype: {linktype}", "_outcome": "noLink"}
        if len(pool) == 1:
            return {"response_status": 307, "data": pool[0], "_fallback": unserved(pool, ranges, context)}
        # Section 2.6.3, step 7: no best match among links of the same type (example 11)
        return {"response_status": 300, "data": pool, "linktype_key": key, "_fallback": unserved(pool, ranges, context)}

    except Exception:
        logger.error('_answer_link_type error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}


def get_compressed_link(uncompressed_link: str) -> dict[str, Any]:
    try:
        compressed_link = compress_gs1_digital_link(uncompressed_link)
        if compressed_link.get('SUCCESS'):
            return {'response_status': 200, 'COMPRESSED_LINK': compressed_link['COMPRESSED']}
        return {'response_status': 400,
                'error': 'Compression failed. Check GS1 Digital Link syntax is correct before compressing'}

    except ToolkitBusy as e:
        logger.warning('get_compressed_link: %s', e)
        return {'response_status': 503, 'error': 'The resolver is busy: try again in a moment'}
    except Exception as e:
        logger.warning('get_compressed_link error: %s', e)
        return {'response_status': 400,
                'error': 'Unexpected error occurred. Check GS1 Digital Link syntax is correct before compressing'}


def _clean_q_values_from_header_entries(header_values_list: list[str]) -> list[str]:
    """
    Returns a new list with quality-value parameters stripped (e.g., ';q=0.8').
    Does not mutate the input list.
    :param header_values_list:
    :return: cleaned list
    """
    return [entry.split(';')[0] for entry in header_values_list]


# Namespace of the gs1: prefix (GS1-Conformant Resolver 1.2.1, section 2.14: "gs1:pip expands to
# https://ref.gs1.org/voc/pip"). Documents keep the official code's https://gs1.org/voc/ keys; linksets sent to
# clients use this namespace (deliberate change to official code, finding F22).
GS1_VOC = 'https://ref.gs1.org/voc/'
_GS1_VOC_ALIASES = ('https://gs1.org/voc/', 'http://gs1.org/voc/', 'https://www.gs1.org/voc/',
                    'http://www.gs1.org/voc/', 'http://ref.gs1.org/voc/')


def public_linktype_key(key: str) -> str:
    """A link type key of a stored document as it is published: any address of the GS1 Web vocabulary becomes
    https://ref.gs1.org/voc/ (section 2.14); link types of other namespaces are returned unchanged."""
    for alias in _GS1_VOC_ALIASES:
        if key.lower().startswith(alias):
            return GS1_VOC + key[len(alias):]
    return key


def format_linkset_for_external_use(response_data: dict[str, Any], identifiers: str, as_json_ld: bool = False) -> dict[str, Any]:
    """
    Builds the linkset for the client.
    - Default: plain RFC 9264 ({"linkset": [...]}) that validates against https://ref.gs1.org/standards/resolver/linkset-schema;
      the JSON-LD context is referenced in the Link header.
    - as_json_ld=True (Accept: application/ld+json): same content with the @context embedded (section 2.10).
    """
    root = public_root()                       # the anchors are on the name the request was made on
    linkset = []
    for item in response_data['data']:
        out = {}
        for key, value in item.items():
            if key.startswith('_'):
                continue
            if key == 'anchor':
                out['anchor'] = value if str(value).startswith('http') else f"{root}{value}"
            elif key in ('itemDescription', 'description'):
                if value:
                    out[key] = value
            elif key.startswith('https://gs1.org/voc/') or key.startswith('http'):
                links = value if isinstance(value, list) else [value]
                clean = []
                for link in links:
                    if not isinstance(link, dict):
                        continue
                    link = _public_link(link)
                    if 'hreflang' in link:
                        link['hreflang'] = [h for h in link['hreflang'] if h != 'und']
                        if not link['hreflang']:
                            del link['hreflang']
                    clean.append(link)
                if clean:
                    out.setdefault(public_linktype_key(key), []).extend(clean)
        linkset.append(out)

    if not as_json_ld:
        return {"linkset": linkset}

    ai_code = identifiers.split('/')[1]
    ai_value = identifiers.split('/')[2]
    response_linkset = {
        "@context": {
            "schema": "https://schema.org/",
            "gs1": GS1_VOC,
            "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
            "dcterms": "http://purl.org/dc/terms/",
            "href": "@id",
            "hreflang": {"@id": "dcterms:language", "@container": "@set"},
            "title": {"@id": "dcterms:title"},
            "type": {"@id": "dcterms:format"},
            "itemDescription": {"@id": "rdfs:comment"},
            "linkset": "@nest"
        },
        "@id": f"{root}/{ai_code}/{ai_value}",
        "gs1:elementStrings": f"({ai_code}){ai_value}",
        "linkset": linkset,
    }
    return response_linkset



def read_document(gs1dl_identifier: str, doc_id: str, qualifier_path: str | None = '/', linktype: str | None = None, accept_language_list: list[str] | None = None, context: str | None = None,
                  media_types_list: list[str] | None = None, linkset_requested: bool = False,
                  strict: bool = False, offer_choice: bool = False) -> tuple[dict[str, Any], str | None]:
    """
    Resolves the request by walking the GTIN hierarchy (GS1-Conformant Resolver Standard 2.5.9/2.5.10):
    entries that apply to the requested path are evaluated from the most specific (e.g. batch/lot) to the
    least specific (GTIN). Redirection: the first level holding the requested link wins; if none does,
    404 (section 2.6.2). Linkset: gathers the links of every applicable level, each with its own anchor.
    strict: the strict mode is on for the key's organisation (ADR 0022, section 2.4): a safety-critical link type
    asked with a batch or serial number is answered only by a record naming it; a link held only by a less specific
    level is withheld (404, _outcome and _match "withheld", _anchor the level that holds it).
    offer_choice: the request comes from a browser; a safety-critical link that does not serve the request's language
    or context is offered as a choice (300) instead of a redirect (ADR 0028). A 307 or 300 carries "_fallback", the
    preferences its links do not serve.
    Always returns the tuple (response, Link header).
    """
    try:
        doc_data = _validate_and_fetch_document(gs1dl_identifier, qualifier_path, doc_id)
        if doc_data['response_status'] != 200:
            return doc_data, None

        database_doc = doc_data['data']
        accept_language_list = accept_language_list or []     # q-values kept: language_ranges() orders by them
        media_types_list = _clean_q_values_from_header_entries(media_types_list) if media_types_list else []
        default_linktype = database_doc.get('defaultLinktype', '')
        path_qualifiers = _parse_qualifier_path(qualifier_path)

        applicable = []
        for entry in database_doc['data']:
            doc_qualifiers = entry.get('qualifiers') or []
            applies, template_variables = _entry_applies(path_qualifiers, doc_qualifiers)
            if not applies:
                continue
            if template_variables:
                entry['linkset'] = _replace_linkset_template_variables(entry['linkset'], template_variables)
            entry['_qualifier_path'] = _qualifier_path_from(doc_qualifiers, template_variables)
            entry['linkset'] = [with_default_multi(item, default_linktype) for item in entry['linkset']]
            # Most granular first: a serial number (or TPX) names one unit, so its record outranks a batch or
            # variant record even with fewer qualifiers (GS1-Conformant Resolver 1.2.1, section 2.5.9, rule 4:
            # 01+21 before 01+22+10); otherwise the record with more qualifiers wins.
            entry['_specificity'] = (any(k in _UNIT_QUALIFIERS for q in doc_qualifiers for k in q), len(doc_qualifiers))
            applicable.append(entry)

        if not applicable:
            return {"response_status": 404, "error": f"No links found for {gs1dl_identifier}{qualifier_path or ''}",
                    "_outcome": "unknown"}, None

        applicable.sort(key=lambda e: e['_specificity'], reverse=True)
        identifier = _encoded_identifier(gs1dl_identifier)
        pointer = _author_link_header_with_pointer_to_linkset(
            [{"anchor": identifier + (qualifier_path or '').rstrip('/')}])

        if linkset_requested:
            merged = []
            for entry in applicable:
                for item in entry['linkset']:
                    item = dict(item)
                    item['anchor'] = identifier + entry['_qualifier_path']
                    merged.append(item)
            # the most specific level that applies, for the notice on the item's page (ADR 0022, section 2.3)
            return {"response_status": 200, "data": merged,
                    "_anchor": identifier + applicable[0]['_qualifier_path'],
                    "_match": answering_match(path_qualifiers, applicable[0].get('qualifiers') or [])}, pointer

        last_result = None
        stops = strict and resolution.applies(normalise_linktype(linktype), path_qualifiers)
        for entry in applicable:
            result = _handle_link_type(linktype, default_linktype, entry['linkset'],
                                       accept_language_list, context, media_types_list, offer_choice=offer_choice)
            if stops and result['response_status'] in (300, 307) \
                    and not resolution.may_answer(path_qualifiers, entry.get('qualifiers') or []):
                # the strict mode: a less specific level holds the link; nobody receives it as the batch's
                return {"response_status": 404, "error": f"No link registered at this level for linktype: {linktype}",
                        "_outcome": "withheld", "_match": "withheld",
                        "_anchor": identifier + entry['_qualifier_path']}, None
            if result['response_status'] == 300:
                result['anchor'] = identifier + entry['_qualifier_path']   # the level whose links are offered
            if result['response_status'] in (300, 307):
                # the level that answered, for the request log (ADR 0006) and the Resolution-* headers (ADR 0022);
                # web_namespace removes these keys before answering
                result['_level'] = entry['_qualifier_path']
                result['_anchor'] = identifier + entry['_qualifier_path']
                result['_match'] = answering_match(path_qualifiers, entry.get('qualifiers') or [])
                return result, pointer
            if result['response_status'] >= 500:
                return result, None
            last_result = result

        return last_result or {"response_status": 404, "error": "No link found", "_outcome": "noLink"}, None

    except ToolkitBusy:
        raise
    except Exception:
        logger.error('read_document: Internal Server Error', exc_info=True)
        return {"response_status": 500, "error": INTERNAL_ERROR}, None
