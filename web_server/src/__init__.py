from flask_restx import Api
from flask import Flask, Response
from flask import Blueprint
from flask_cors import CORS
import logging
import os
import re
from typing import Any
import db_budget
import domains
import example_secrets
import forwarding
import gs1_syntax
import landing
import request_log
import resolution
import service_db
import settings_age
import web_logic
import web_pages
from web_namespace import web_namespace
from mongo_db_init import mongo, init_mongo

logger = logging.getLogger(__name__)

_SLASHES = re.compile(r'/{2,}')


class CollapsedSlashes:
    """WSGI middleware: repeated slashes in a request's path read as one, before the routes and the organisations' domains
    see it (finding F-034, Documentation/adr/0071-adversarial-verification.md section 6). Werkzeug's routing answered a
    path such as //01/<GTIN> with a 308 to the same path built from the request's scheme and Host: behind the
    installation's proxy, which passes the URI as received and the upstream's name as Host, a redirect to
    http://resolver-web/api/01/<GTIN>, a name that exists only inside the containers' network. The qualifiers already
    read empty segments as nothing (web_namespace._request_segments); now the key does too. The raw URI keeps its
    percent-encoded slashes (a '/' inside a value), so only empty segments go."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO', '')
        if '//' in path:
            environ['PATH_INFO'] = _SLASHES.sub('/', path)
        for name in ('RAW_URI', 'REQUEST_URI'):
            raw = environ.get(name)
            if raw and raw.startswith('/') and '//' in raw.partition('?')[0]:
                raw_path, sep, query = raw.partition('?')
                environ[name] = _SLASHES.sub('/', raw_path) + sep + query
        return self.app(environ, start_response)


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    # create and configure the app
    app = Flask(__name__, instance_relative_config=True, static_folder='public')

    # turn off requiring different routes if the URL ends with a '/'.
    # This will affect all routes, ensuring that any request URL with a trailing slash is matched to its non-slash counterpart.
    app.url_map.strict_slashes = False
    # and never a redirect for repeated slashes (finding F-034): CollapsedSlashes reads them as one, below
    app.url_map.merge_slashes = False

    # Enable CORS (cross-site scripting allowed)
    CORS(app)

    # the GS1 Barcode Syntax Engine loaded before the first request (its absence is logged now, not at a scan)
    gs1_syntax.available()

    server_description = f"The web server is running at https://{os.getenv('FQDN', 'set-domain-name-in-env-variable-FQDN.com')}"
    logger.info(server_description)

    # the resolver's own MongoDB user, never the root one (ADR 0030); its example password refused outside development
    example_secrets.refuse(['RESOLVER_DB_PASSWORD'])
    example_secrets.warn(['MONGO_URI'], logger)
    mongo_url = service_db.uri('RESOLVER', logger)
    # Log the host only — do not log credentials
    logger.info("Connecting to MongoDB at %s", service_db.host_of(mongo_url))
    app.config["MONGO_URI"] = mongo_url
    app.config["MONGO_DBNAME"] = "resolver_ce"

    # initialise the MongoDB connection
    init_mongo(app)
    logger.info("MongoDB connection initialised")
    # the time a request may spend reading MongoDB (finding F-032, Documentation/adr/0052-database-time-budget.md)
    if db_budget.invalid():
        logger.warning("%s must be a whole number of milliseconds from %d to %d: %d is used.", db_budget.SETTING,
                       db_budget.MIN_MS, db_budget.MAX_MS, db_budget.DEFAULT_MS)
    logger.info("A request may spend %.1f s reading MongoDB", db_budget.seconds())
    # the GS1 Digital Link Toolkit's processes (U-002, Documentation/adr/0047-toolkit-processes.md §2.8)
    for name in web_logic.TOOLKIT_INVALID:
        default, low, high = web_logic.TOOLKIT_SETTINGS[name]
        logger.warning("%s must be a whole number from %d to %d: %d is used.", name, low, high, default)
    logger.info("The GS1 Digital Link Toolkit: at most %d Node.js processes in each server process, a turn waited for "
                "up to %.2f s, an answer for up to %.1f s", web_logic.TOOLKIT_PROCESSES, web_logic.TOOLKIT_WAIT,
                web_logic.TOOLKIT_TIMEOUT)
    # how long the caches may go on with the portal's settings they cannot read again (finding F-033,
    # Documentation/adr/0053-settings-age.md)
    if settings_age.invalid():
        logger.warning("%s must be a whole number of seconds from %d to %d: %d is used.", settings_age.SETTING,
                       settings_age.MIN_S, settings_age.MAX_S, settings_age.DEFAULT_S)
    logger.info("The portal's settings are used for %d s at most when they cannot be read again", settings_age.limit())

    with app.app_context():
        # setting up a blueprint for your API routes
        # If this server is going to run standalone and not by proxied the NGINX proxy server in this project,
        # then you can change your url_prefix to '/', otherwise your GS1 Digital Link URLs would have to be prefixed
        # with '/api' which is not the standard way to use GS1 Digital Link URLs. The reason for '/api' is for use
        # with the NGINX proxy server in this project with this setting:
        #   location / {
        #                  proxy_pass http://web-service:4000/api/; <-- this is the /api prefix in use
        #                  proxy_buffer_size 16k;
        #                  proxy_buffers 4 16k;
        #                  proxy_busy_buffers_size 16k;
        #              }
        api_blueprint = Blueprint('api', __name__, url_prefix='/api')

        # setting up restx API and binding it with blueprint
        api = Api(api_blueprint, version='1.0', title='GS1 Resolver Community Edition API', description='')

        api.doc(
            description=f"{server_description}.\n\n"

        )

        # adding namespace (which contains routes) to api
        api.add_namespace(web_namespace)

        # registering api blueprint to app
        app.register_blueprint(api_blueprint)

    # The log of resolver requests (ADR 0006): the routes note what they resolved, these hooks time the request and
    # queue its event; a background thread writes it to resolver_log.requests. A test may set its own collection. How
    # long events are kept is read from the portal's database (section 8 of the ADR).
    if request_log.WRITER.collection is None:
        request_log.WRITER.collection = lambda: mongo.cx[request_log.DB_NAME][request_log.COLLECTION]
    if request_log.RETENTION.database is None:
        request_log.RETENTION.database = lambda: mongo.cx[domains.portal_db_name()]
    app.before_request(request_log.start)
    app.after_request(request_log.record)

    # The organisations' own domains (Documentation/adr/0009-tenant-domains.md): read from the portal's database with
    # the same connection; the middleware removes a domain's path stem before the routes see the path.
    if domains.MAP.database is None:
        domains.MAP.database = lambda: mongo.cx[domains.portal_db_name()]
    app.wsgi_app = domains.Middleware(app.wsgi_app)
    # repeated slashes read as one before the domains' middleware and the routes see the path (finding F-034)
    app.wsgi_app = CollapsedSlashes(app.wsgi_app)
    # every database read of a request, the domains' above included, within one time budget (finding F-032,
    # Documentation/adr/0052-database-time-budget.md)
    app.wsgi_app = db_budget.Budget(app.wsgi_app)
    # The brands of the item's page (Documentation/adr/0011-item-page.md), from the same database
    if landing.BRANDS.database is None:
        landing.BRANDS.database = lambda: mongo.cx[domains.portal_db_name()]
    # Forwarding by prefix and the resolver of last resort (Documentation/adr/0018-forwarding.md), from the same database
    if forwarding.FORWARDING.database is None:
        forwarding.FORWARDING.database = lambda: mongo.cx[domains.portal_db_name()]
    # The strict mode for safety-critical link types (Documentation/adr/0022-answering-level.md), from the same database
    if resolution.STRICT.database is None:
        resolution.STRICT.database = lambda: mongo.cx[domains.portal_db_name()]
    # The installation's appearance (Documentation/adr/0019-appearance.md): title, logo and colours of its pages
    if web_pages.APPEARANCE.database is None:
        web_pages.APPEARANCE.database = lambda: mongo.cx[domains.portal_db_name()]

    @app.after_request
    def add_headers(response: Response) -> Response:
        response.headers['Access-Control-Allow-Methods'] = 'GET, HEAD, OPTIONS'
        # Resolution-Anchor and Resolution-Match: the level that answered (ADR 0022); Resolution-Fallback: the
        # language or context asked that the links given do not serve (ADR 0028)
        response.headers['Access-Control-Expose-Headers'] = \
            'Link, Location, Resolution-Anchor, Resolution-Match, Resolution-Fallback'
        # the browser's rules (ADR 0038, finding F-021): a page runs and styles only its own elements, nothing frames
        # it, no type is guessed, and the address of a scanned item goes to no other site
        response.headers.setdefault('Content-Security-Policy', web_pages.content_security_policy())
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        return response

    return app
