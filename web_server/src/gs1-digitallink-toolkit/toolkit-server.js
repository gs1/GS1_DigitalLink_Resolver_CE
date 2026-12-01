// The GS1 Digital Link Toolkit and the GS1 Barcode Syntax Engine for the resolver, in one long-lived Node.js process
// (Documentation/adr/0047-toolkit-processes.md §2.7, residual (1) of finding U-002). web_logic.py starts a few of these
// and sends each request as one line of JSON on standard input; the answer is one line of JSON on standard output:
//
//   {"op": "uncompress", "arg": "ARFKk4XBoA"}            → {"ok": true, "result": {...analyseURI's structured output}}
//   {"op": "compress",   "arg": "/01/09506000134352"}    → {"ok": true, "result": {"COMPRESSED": "/ARFKk4XBoA", ...}}
//   {"op": "check",      "arg": "https://…/01/…/10/A"}  → {"ok": true, "result": {}}  (the engine accepts it)
//   anything the toolkit or the engine refuses           → {"ok": false, "error": "<its message>"}
//
// The answers are those of the scripts each request used to start (callGS1toolkit.js, callGS1encoder.js), so the
// resolver behaves as before without a Node.js start-up per request. The process ends when its input closes (the
// server process that started it has gone). Nothing else is written to standard output.
import readline from "node:readline";
import GS1DigitalLinkToolkit from "./GS1DigitalLinkToolkit.js";

console.log = console.error;          // a library's message never mixes with the answers
const toolkit = new GS1DigitalLinkToolkit();
let encoder = null;                   // the syntax engine, loaded at its first use (only without the Python library)

async function syntaxEngine() {
    if (!encoder) {
        const { GS1encoder } = await import("gs1encoder");
        const loaded = new GS1encoder();
        await loaded.init();
        encoder = loaded;
    }
    return encoder;
}

function stem(arg) {
    return "https://example.org" + (arg.startsWith("/") ? arg : "/" + arg);
}

// callGS1toolkit.js, without its process
function uncompress(arg) {
    let result = toolkit.analyseURI(stem(arg), true).structuredOutput;
    if (typeof result === "string") {
        result = result.trim().length > 0 ? JSON.parse(result) : {};
    }
    result.SUCCESS = !!result.identifiers;
    return result;
}

function compress(arg) {
    const compressed = toolkit.compressGS1DigitalLink(stem(arg), false, "https://example.org", false, false, true);
    const result = { COMPRESSED: compressed.replace("https://example.org", "").trim() };
    result.SUCCESS = !!result.COMPRESSED;
    return result;
}

// callGS1encoder.js, without its process: a GS1 Digital Link URI through the engine's parser, an element string
// turned into a GS1 Digital Link URI
async function check(arg) {
    const engine = await syntaxEngine();
    if (arg.startsWith("https://") || arg.startsWith("http://")) {
        engine.dataStr = arg;
    } else {
        engine.aiDataStr = arg;
        engine.getDLuri(null);
    }
    return {};
}

const OPERATIONS = { uncompress, compress, check };

async function answer(line) {
    let request;
    try {
        request = JSON.parse(line);
    } catch (e) {
        return { ok: false, error: "not JSON" };
    }
    const operation = OPERATIONS[request && request.op];
    if (!operation || typeof request.arg !== "string") {
        return { ok: false, error: "unknown request" };
    }
    try {
        return { ok: true, result: await operation(request.arg) };
    } catch (e) {
        return { ok: false, error: String((e && e.message) || e) };
    }
}

// One request at a time, in the order received: web_logic.py sends the next only after reading an answer.
const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of lines) {
    process.stdout.write(JSON.stringify(await answer(line)) + "\n");
}
process.exit(0);
