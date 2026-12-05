import hmac
import os
from typing import Any

from flask import request, abort, Response
from flask_restx import Namespace, Resource, fields
import logging
import bodies
import data_entry_logic
import revision
from models.request_models import register_request_models
from models.response_models import register_response_models

data_entry_namespace = Namespace(
    '', 
    description='Resolver data entry operations', 
    authorizations={
        'BearerAuth': {
            'type': 'apiKey',
            'in': 'header',
            'name': 'Authorization',
            'description': 'Use format: Bearer <SESSION_TOKEN>'
        }
    }
)

logger = logging.getLogger(__name__)

new_document_model, new_document_link_model = register_request_models(data_entry_namespace)
new_document_response_item_model = register_response_models(data_entry_namespace)


def _json_body(object_only: bool = False, kind: str = "") -> tuple[Any, tuple[dict[str, Any], int] | None]:
    """
    The request's JSON body and None, or None and the 400 answer when it cannot be read (or, with object_only, is not
    an object). The official handlers read request.json inside their catch-all, so a body that was not JSON answered
    500 "Error creating document:400 Bad Request", and a DELETE with one went on to delete the whole document.
    kind ("entries", "put", "delete"): the body's fields checked too (bodies.problem(), ADR 0067), 400 naming the
    first one that does not have its kind; the official handlers answered 500 to most of them.
    """
    data = request.get_json(silent=True)
    if data is None:
        return None, ({"response_status": 400, "error": "Request body is not valid JSON"}, 400)
    if object_only and not isinstance(data, dict):
        return None, ({"response_status": 400, "error": "Request body must be a JSON object"}, 400)
    problem = bodies.problem(data, kind) if kind else None
    if problem:
        return None, ({"response_status": 400, "error": problem}, 400)
    return data, None


def _names_links(data: dict[str, Any]) -> bool:
    """Whether a DELETE's body names links to remove: 'links' a non-empty list of objects. The official handler took
    any other body ({}, the qualifiers alone, "links": []) for a request to delete the whole document."""
    links = data.get('links')
    return isinstance(links, list) and bool(links) and all(isinstance(link, dict) for link in links)


def _record_qualifiers(data: dict[str, Any]) -> list[dict[str, str]] | None:
    """The qualifiers of a DELETE that removes one record ({"removeRecord": true, "qualifiers": [...]}, ADR 0023): a
    list of objects of one AI and its value each, [] (or absent) for the key's own record; None when malformed."""
    qualifiers = data.get('qualifiers', [])
    if not isinstance(qualifiers, list) or not all(
            isinstance(q, dict) and len(q) == 1 and all(isinstance(k, str) and isinstance(v, str) for k, v in q.items())
            for q in qualifiers):
        return None
    return qualifiers


class TokenResource(Resource):
    @staticmethod
    def is_auth_token_ok() -> dict[str, bool | str]:
        auth_header = request.headers.get('Authorization')
        if not auth_header:
            return {'result': False, 'message': "Missing Authorization Header"}

        # Remove 'Bearer ' from the start of the auth_header to get the token
        session_token = auth_header.replace('Bearer ', '')
        expected_token = os.environ.get('SESSION_TOKEN', '')
        if expected_token and hmac.compare_digest(session_token, expected_token):
            return {'result': True, 'message': "Token is valid"}

        return {'result': False, 'message': "Token is invalid"}


# The document id of /{anchor_ai_code}/{anchor_ai}: '8004' and 'A_B' -> '8004_A_B'. The first '_' of an id ends the
# AI (Documentation/adr/0049-data-entry-anchors.md), so a path whose AI part has a '_' would name another anchor's
# document (/8004_A/B is /8004/A_B): it is refused, as a path with more segments is (finding U-004).
ANCHOR_PATH_ERROR = {"response_status": 400,
                     "error": "The path is /{AI}/{value}: the AI without '_', the value without '/'"}


def _precondition() -> tuple[list[str] | None, list[str] | None] | None:
    """The If-Match and If-None-Match headers of a write (ADR 0058), None when the request has neither: the write then
    behaves as the official API's."""
    tags = revision.tags(request.headers.get('If-Match')), revision.tags(request.headers.get('If-None-Match'))
    return tags if tags != (None, None) else None


def _document_id(anchor_ai_code: str, anchor_ai: str) -> str | None:
    if not anchor_ai_code or '_' in anchor_ai_code or not anchor_ai:
        return None
    return f'{anchor_ai_code}_{anchor_ai}'


@data_entry_namespace.route('/heartbeat')
class HeartBeat(TokenResource):
    @data_entry_namespace.doc(description="Check if the server is running")
    def get(self) -> tuple[dict[str, str], int]:
        return {'response_message': 'Server is running!'}, 200


@data_entry_namespace.route('/new')
class NewDocOperations(TokenResource):
    @data_entry_namespace.doc(
        description=(
            "Create or update one or more GS1 Digital Link resolver documents.\n\n"
            "The endpoint accepts the following payloads:\n"
            "- a single Resolver CE v3 data-entry document (see `NewDocument` model),\n"
            "- a list of Resolver CE v3 documents, or\n"
            "- the legacy Resolver v2 data-entry format, which will be converted to v3 automatically.\n\n"
            "If a document with the same anchor already exists in the database, the data is "
            "updated (upsert behaviour). Otherwise, a new document is created."
        ),
        body=new_document_model,
        responses={
            200: (
                'Document updated successfully.',
                new_document_response_item_model
            ),
            201: (
                'Documents created successfully.',
                fields.List(fields.Nested(new_document_response_item_model))
            ),
            400: 'Invalid data format. The payload could not be interpreted as v2 or v3 data-entry.',
            412: 'An If-Match or If-None-Match header (ADR 0058) does not hold for a record named: nothing written.',
            401: 'Missing Authorization Header',
            403: 'Token is invalid.',
            415: 'Request must be in JSON format (Content-Type must be application/json).',
            500: 'Internal server error'
        },
        security='BearerAuth'
    )
    def post(self) -> tuple[Any, int] | Response:
        try:
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            if not request.is_json:
                return "Request must be in JSON format", 415

            data, refusal = _json_body(kind="entries")
            if refusal:
                return refusal
            response_data, http_response_status = data_entry_logic.create_document(data, _precondition())
            return response_data, http_response_status

        except Exception:
            # the exception to the log, a fixed text to the caller (finding U-006, ADR 0050)
            logger.error('Error creating document', exc_info=True)
            abort(500, description="Error creating document: see the data entry service's log")


@data_entry_namespace.route('/validate')
@data_entry_namespace.doc(security='BearerAuth', responses={401: 'Missing Authorization Header', 403: 'Token is invalid.'})
class ValidateOperations(TokenResource):
    @data_entry_namespace.doc(description="Checks one or more v3 entries as POST /new would (registration rules, "
                                          "targets and values) and stores nothing: {\"problems\": [{\"item\", \"error\"}]}")
    def post(self) -> tuple[Any, int] | Response:
        token_result = self.is_auth_token_ok()
        if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
            return token_result['message'], 401
        elif not token_result['result']:
            return token_result['message'], 403
        if not request.is_json:
            return "Request must be in JSON format", 415
        data, refusal = _json_body(kind="entries")
        if refusal:
            return refusal
        return data_entry_logic.validate_documents(data), 200


# Every protected resource declares the BearerAuth scheme so that Swagger UI's "Authorize" value is
# sent with its requests (without it the page calls these endpoints without the token and gets 401).
@data_entry_namespace.route('/summary')
@data_entry_namespace.doc(security='BearerAuth', responses={401: 'Missing Authorization Header', 403: 'Token is invalid.'})
class DocSummary(TokenResource):
    @data_entry_namespace.doc(description="One line per record (anchor + qualifiers) with its item description, "
                                          "default link type and number of links; ?links=true adds the links",
                              params={'links': 'true to include each record\'s links'})
    def get(self) -> tuple[Any, int] | Response:
        try:
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            include_links = request.args.get('links', '').lower() in ('1', 'true', 'yes')
            response_data = data_entry_logic.read_summary(include_links)
            return response_data, response_data['response_status']

        except Exception as e:
            logger.warning('Error getting the summary %s', e)
            abort(500, description="Error getting the summary")


@data_entry_namespace.route('/index')
@data_entry_namespace.doc(security='BearerAuth', responses={401: 'Missing Authorization Header', 403: 'Token is invalid.'})
class DocOperationsAll(TokenResource):
    @data_entry_namespace.doc(description="Get the index for all documents in the database")
    def get(self) -> tuple[dict[str, Any], int] | Response:
        try:
            # The index lists every registered identifier: without a token anyone could enumerate
            # the whole catalogue, so it is protected like the other data entry operations.
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            response_data = data_entry_logic.read_index()
            return response_data, response_data['response_status']

        except Exception as e:
            logger.warning('Error getting document %s', e)
            abort(500, description="Error getting document index")


@data_entry_namespace.route('/<anchor_ai_code>/<anchor_ai>')
@data_entry_namespace.doc(security='BearerAuth')
class DocOperations(TokenResource):
    @data_entry_namespace.doc(description="Retrieve a document using its anchor")
    def get(self, anchor_ai_code: str, anchor_ai: str) -> tuple[Any, int] | Response:
        try:
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            document_id = _document_id(anchor_ai_code, anchor_ai)
            if document_id is None:
                return ANCHOR_PATH_ERROR, 400
            response_data = data_entry_logic.read_document(document_id)
            return response_data, response_data['response_status']

        except Exception as e:
            logger.warning('Error getting document %s', e)
            abort(500, description="Error getting document")

    @data_entry_namespace.doc(description="Update a document using its anchor. "
                         "The links sent are merged into the record (matched by linktype, hreflang and context); "
                         "an optional 'removeLinks' list names links removed in the same write (ADR 0059; one not "
                         "found is ignored, 'removedLinks' in the answer counts those removed; 400 when a link is "
                         "both sent and named, or the record would keep no link). "
                         "Optional If-Match: \"<revision>\" (or *) and If-None-Match: * headers make the write "
                         "conditional on the record named (ADR 0058): 412 with nothing written when it fails; the "
                         "answer gives the record's new revision.",
             params={'anchor': 'The anchor of the document to update'})
    def put(self, anchor_ai_code: str, anchor_ai: str) -> tuple[Any, int] | Response:
        try:
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            if not request.is_json:
                return "Request must be in JSON format", 415

            data, refusal = _json_body(object_only=True, kind="put")
            if refusal:
                return refusal
            document_id = _document_id(anchor_ai_code, anchor_ai)
            if document_id is None:
                return ANCHOR_PATH_ERROR, 400
            response_data, http_response_status = data_entry_logic.update_document(document_id, data,
                                                                                   _precondition())
            return response_data, http_response_status

        except Exception:
            # the exception to the log, a fixed text to the caller (finding U-006, ADR 0050)
            logger.error('Error updating document', exc_info=True)
            abort(500, description="Error updating document: see the data entry service's log")

    @data_entry_namespace.doc(description="Delete a document or remove specific links from it using its anchor. "
                         "If a JSON body with a 'links' list is provided, only the matching links "
                         "are removed (matched by linktype, hreflang and context). "
                         "A body {\"removeRecord\": true, \"qualifiers\": [...]} removes one record (the one "
                         "with those qualifiers; none for the key's own record) and keeps the others, in one atomic "
                         "write; the document goes with its last record (404 when there is no such record). "
                         "If no body is provided, the entire document is deleted; a body that names no link "
                         "(no 'links', an empty list) and does not remove a record is refused with 400. "
                         "Optional If-Match: \"<revision>\" (or *) and If-None-Match: * headers make the write "
                         "conditional on the record named (ADR 0058): 412 with nothing written when it fails; the "
                         "answer gives the record's new revision.",
             params={'anchor': 'The anchor of the document to delete or modify'})
    def delete(self, anchor_ai_code: str, anchor_ai: str) -> tuple[Any, int] | Response:
        try:
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            document_id = _document_id(anchor_ai_code, anchor_ai)
            if document_id is None:
                return ANCHOR_PATH_ERROR, 400

            # A JSON body removes the links it names (a partial delete); without a body the whole document is
            # deleted. A body that cannot be read, or names no link, is refused, never taken for no body.
            if request.is_json and request.content_length:
                data, refusal = _json_body(object_only=True, kind="delete")
                if refusal:
                    return refusal
                if 'removeRecord' in data:
                    qualifiers = _record_qualifiers(data)
                    if data['removeRecord'] is not True or 'links' in data or qualifiers is None:
                        return {"response_status": 400,
                                "error": "A DELETE that removes a record has 'removeRecord': true, the record's "
                                         "'qualifiers' (a list of {AI: value}; none for the key's own record) and "
                                         "no 'links'"}, 400
                    response_data, http_response_status = data_entry_logic.delete_record(document_id, qualifiers,
                                                                                         _precondition())
                    return response_data, http_response_status
                if not _names_links(data):
                    return {"response_status": 400,
                            "error": "A DELETE with a body removes the links it names: 'links' must be a non-empty "
                                     "list of links. Send no body to delete the whole document"}, 400
                response_data, http_response_status = data_entry_logic.delete_links(document_id, data, _precondition())
                return response_data, http_response_status

            response_data = data_entry_logic.delete_document(document_id)
            return response_data, response_data['response_status']

        except Exception as e:
            logger.warning('Error deleting document: %s', e)
            abort(500, description="Error deleting document")


@data_entry_namespace.route('/<anchor_ai_code>/<anchor_ai>/<path:extra_segments>')
@data_entry_namespace.doc(security='BearerAuth')
class DocOperationsQualified(TokenResource):
    @data_entry_namespace.doc(description="Answers 400: an anchor is /{AI}/{value}, and a record's qualifiers are "
                                          "read with GET /{AI}/{value}")
    def get(self, anchor_ai_code: str, anchor_ai: str, extra_segments: str) -> tuple[Any, int] | Response:
        try:
            token_result = self.is_auth_token_ok()
            if not token_result['result'] and token_result['message'] == "Missing Authorization Header":
                return token_result['message'], 401
            elif not token_result['result']:
                return token_result['message'], 403

            # An anchor is /AI/value (ADR 0049). The official route read /01/X/10/Y as the document 01_X_10_Y, which
            # only a malformed anchor could write; such a document is now read as /01/X_10_Y (finding U-004)
            return ANCHOR_PATH_ERROR, 400

        except Exception as e:
            logger.warning('Error getting document %s', e)
            abort(500, description="Error getting document")