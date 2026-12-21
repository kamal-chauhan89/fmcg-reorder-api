# FMCG kirana reorder — Bolna voice agent

A Hinglish voice agent for an FMCG distributor. On beat day it calls a kirana shop owner and takes
the weekly reorder. It recaps the last order, pitches the current scheme once, reads the order
back with a total from the system, and places it. Side paths handle "no order today", complaints,
"call me later" and wrong numbers.

- **Voice platform:** [Bolna](https://platform.bolna.ai) graph agent ("FMCG Kirana Reorder (Pooja)")
- **Backend:** a [Beeceptor](https://beeceptor.com) mock that stands in for the distributor's
  order system (stock, quote and order with server-side totals, callback and escalation logging)
- All shop, product and price data is fictional.

## Call flow

```
greeting ──► order_taking ──► confirm_order ──► order_close (static, ends call)
   │            │  check_stock     place_order (forced)
   │            │  get_quote
   │            ├─► objection ──► no_order_close / back to order_taking
   │            ├─► issue (log_escalation) ──► issue_close / back to order_taking
   │            └─► callback (log_callback) ──► callback_close
   ├─► callback
   ├─► issue
   └─► wrong_number_close
```

Why there is a separate `confirm_order` node: when `place_order` sat in `order_taking`, the
router left the node as soon as the owner said yes, before the LLM called the tool. Orders were
"confirmed" in speech but never placed. Now `order_taking` only quotes and reads back.
`confirm_order` forces `place_order` on entry, and only then can the call close.

## Files

| File | What it is |
|---|---|
| `create_bolna_agent.py` | The whole agent as code: persona, node prompts, edges, voice and model settings. `--dry-run` writes `bolna_agent.json`; `--create` creates it via Bolna's API; `--call` places one test call. |
| `bolna_agent.json` | Generated config (do not edit by hand) |
| `beeceptor/bolna_api_tools.json` | The 5 tools exactly as pasted into Bolna (Agent setup → Advanced JSON → API tools) |
| `beeceptor/stock_rule_response.json` | Response for rule `GET /stock` (15 products, one out of stock) |
| `beeceptor/order_rule_response.hbs` | Handlebars response for rule `POST /order`: totals, read-back text, scheme and out-of-stock hints, order id in `place` mode |
| `beeceptor/events_rule_response.hbs` | Response for rule `* ^/(callback\|escalation\|bolna-webhook)` |
| `docs/sample_chat_test.md` | A passing end-to-end chat test with the backend requests it made |
| `flask_app.py` | Older, fuller mock backend (SQLite, dashboard) written for PythonAnywhere. It uses an earlier tool contract (`items` as free text, `/quote`) and is **not** what the live agent calls. Kept for reference. |

## Set up the Beeceptor mock (free plan, 3 rules)

Create an endpoint, then add three rules. Tick **Enable dynamic mock responses** on rules 2 and 3.

1. `GET` path `/stock` → 200, `Content-Type: application/json`, body = `beeceptor/stock_rule_response.json`
2. `POST` path `/order` → 200, body = `beeceptor/order_rule_response.hbs`
3. Any method, path matches regex `^/(callback|escalation|bolna-webhook)` → 200, body =
   `beeceptor/events_rule_response.hbs`

The order rule prices every SKU as `cartons × price_per_carton`, so the agent never does the
arithmetic. With `mode=place` it also returns an `order_id`.

```bash
curl -s -X POST https://<your-endpoint>.free.beeceptor.com/order \
  -H 'Content-Type: application/json' \
  -d '{"mode":"quote","retailer_id":"R001","NDL70":"2","DET1K":"1","SOAP1":"2","BISGL":"5"}'
# total_rupees 14480, scheme_hint asks to pitch 5 cartons of detergent
```

If you use your own endpoint, pass `--base-url https://<your-endpoint>.free.beeceptor.com`.

## Create the agent on Bolna

```bash
python3 create_bolna_agent.py --dry-run          # writes bolna_agent.json, no key needed
export BOLNA_API_KEY=bn-...                      # in your own terminal
python3 create_bolna_agent.py --create           # prints the UI-only steps below
```

Set these in the Graph Agent editor afterwards. Their JSON keys are not documented.

1. `order_taking` and `confirm_order` → Routing model **azure/gpt-5.4**
2. `confirm_order` → Function call **place_order**
3. All static closing nodes → **End call after this message**
4. Languages and Voice → transcriber **Syl**, voice **Sarvam Bulbul v3 / Suhani**

## Test it

- **Chat (cheapest):** Graph Agent → Test agent → **Chat with agent**. Set the call variables
  under the `{ }` Variables button first (values are in `DEMO_SHOPS` in `create_bolna_agent.py`).
  Watch the Beeceptor console: a passing order shows `GET /stock`, one or more
  `POST /order` with `"mode":"quote"`, then one with `"mode":"place"`.
- **Phone:** `python3 create_bolna_agent.py --call +91XXXXXXXXXX` (real call, spends credit).

Script to type as the owner: "Haan boliye, do minute hai" → "Wahi bhej do, bas biscuit 5 carton
kar do. Aur 2 carton sabun bhi daal do" → "Haan theek hai, paanch kar do" (scheme) →
"Haan confirm kar do" → "Nahi bas, dhanyavaad". Expected total: 20400 rupaye.

## Cost note

In the chat test, gpt-5.4-mini routing took a "yes" to the scheme as a "yes" to the order and
skipped the read-back. gpt-5.4 routing fixed it but is roughly 7× the routing cost: about 7¢ of
an 8¢ chat test. For production, try a cheaper fix first: tighter edge conditions, or a
`router` node keyed on a tool result.

## Known limits

- "Sabun" was mapped straight to the in-stock single soap. The agent did not tell the owner
  that the 4-pack was out of stock or ask first.
- Beeceptor's free plan allows 50 requests a day and keeps the endpoint 90 days.
- The mock does not track credit limits or dues; `outstanding_text` is just read from call
  variables.
