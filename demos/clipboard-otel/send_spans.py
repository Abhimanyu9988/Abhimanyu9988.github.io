"""Demo for a YouTube Short: a wallet send form records, as an OpenTelemetry span,
whether the address pasted into the send box matches the address the user copied
inside the same app. Testnet addresses only; no money moves."""
import os, time, json, urllib.request
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

realm, token = os.environ["SPLUNK_REALM"], os.environ["SPLUNK_ACCESS_TOKEN"]
COPIED = "tb1q7zewe9xvfh0vyp2njv3zehdafqhgt597qnh7du"
SWAPPED = "tb1q7z9sjftppepee2l654whheszrekv5j49vqrldu"
provider = TracerProvider(resource=Resource.create({
    "service.name": "wallet-send-demo", "deployment.environment": "clipboard-demo"}))
provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
    endpoint=f"https://ingest.{realm}.signalfx.com/v2/trace/otlp",
    headers={"X-SF-Token": token})))
tracer = provider.get_tracer("wallet-send-demo")

def mask(a):  # keep only the ends in telemetry, never the full address
    return a[:6] + "..." + a[-4:]

mismatches = 0
for i in range(10):
    pasted = SWAPPED if i in (3, 7) else COPIED
    match = pasted == COPIED
    with tracer.start_as_current_span("POST /send") as span:
        span.set_attribute("http.request.method", "POST")
        span.set_attribute("wallet.network", "testnet")
        span.set_attribute("address.copied", mask(COPIED))
        span.set_attribute("address.pasted", mask(pasted))
        span.set_attribute("address.paste_matches_copy", match)
        if not match:
            mismatches += 1
            span.add_event("pasted address differs from copied address",
                           {"same_first_6": pasted[:6] == COPIED[:6], "same_last_2": pasted[-2:] == COPIED[-2:]})
            span.set_attribute("send.blocked", True)
        else:
            span.set_attribute("send.blocked", False)
        tid = format(span.get_span_context().trace_id, "032x")
    print(f"send {i+1}: match={match} trace_id={tid}", flush=True)
    time.sleep(1)
provider.shutdown()

# one counter so a chart can show mismatches
body = json.dumps({"counter": [{"metric": "wallet.send.address_mismatch", "value": mismatches,
                                "dimensions": {"service": "wallet-send-demo", "deployment.environment": "clipboard-demo"}}]}).encode()
req = urllib.request.Request(f"https://ingest.{realm}.signalfx.com/v2/datapoint", data=body,
                             headers={"Content-Type": "application/json", "X-SF-Token": token})
print("datapoint:", urllib.request.urlopen(req).status, "mismatches:", mismatches, "epoch:", int(time.time()))
