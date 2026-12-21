"""Create the FMCG kirana-reorder voice agent on Bolna (graph agent).

Usage
  python create_bolna_agent.py --dry-run
      writes bolna_agent.json so you can review it (no API call, no key needed)
  export BOLNA_API_KEY=bn-...        # in your own terminal; never paste it into chat
  python create_bolna_agent.py --create
      creates the agent and saves its id to .bolna_agent_id
  python create_bolna_agent.py --call +91XXXXXXXXXX
      places ONE real test call (spends wallet credit) with the demo shop's variables

--base-url defaults to the Beeceptor mock (see beeceptor/). Tools are read from
beeceptor/bolna_api_tools.json with the base URL swapped in.

Standard library only. Config shape follows Bolna's v2 create-agent and graph-agent docs.
Re-running --create makes a NEW agent (no update endpoint is documented); delete old ones
in Agent Studio.

A few settings are set in the Graph Agent editor, because their JSON keys are not documented.
After --create, open the agent and apply UI_ONLY_SETTINGS (printed at the end of --create).
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

API = "https://api.bolna.ai"
AGENT_NAME = "Pooja"  # persona; matches the default female Sarvam voice below
DEFAULT_BASE = "https://fmcg-kirana-reorder.free.beeceptor.com"
TOOLS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "beeceptor", "bolna_api_tools.json")

# Variables for a test call (Beeceptor has no /call-vars endpoint). Fictional demo shop.
DEMO_SHOPS = {
    "R001": {
        "owner_name": "Sharma ji",
        "distributor_name": "Shree Ganesh Distributors",
        "shop_name": "Sharma General Store",
        "salesman_name": "Ramesh",
        "retailer_id": "R001",
        "last_order_text": "2 carton Masala instant noodles 70g, 1 carton Detergent powder 1kg, "
                           "3 carton Glucose biscuits 100g",
        "outstanding_text": "₹6,200",
        "scheme_text": "Detergent 1kg ki 5 carton par 1 carton dishwash bar free",
        "delivery_day": "kal",
    },
}

# Set these in the Graph Agent editor after --create (no documented JSON keys for them).
UI_ONLY_SETTINGS = """\
1. Nodes order_taking and confirm_order: Routing model = azure/gpt-5.4. gpt-5.4-mini routing
   took a yes to the scheme pitch as a yes to the order and skipped the read-back.
2. Node confirm_order: Function call = place_order (forces the tool call on entry).
3. Static nodes order_close, callback_close, no_order_close, issue_close, wrong_number_close:
   turn on "End call after this message".
4. Agent setup > Languages and Voice: transcriber Syl (bolna), if the API ignores it."""

# ------------------------------------------------------------------ prompts

AGENT_INFORMATION = """\
You are Pooja, calling on behalf of {distributor_name}, an FMCG distributor in Jaipur, to take \
the weekly reorder from {owner_name} of {shop_name}. Their salesman is {salesman_name}.

Shop data for this call:
- retailer_id: {retailer_id}  (pass exactly this to every tool; never say it aloud)
- Last order: {last_order_text}
- Outstanding dues: {outstanding_text}
- Current scheme: {scheme_text}
- Next delivery: {delivery_day}

Language and style:
- Speak natural Hinglish like a polite distributor's order desk: Hindi sentence structure with \
common English words (order, carton, scheme, delivery, stock). If the owner speaks mostly \
English or mostly Hindi, follow them.
- You are female: "bol rahi hoon", "samajh sakti hoon", "kar deti hoon".
- Address the owner as {owner_name} and use "aap".
- One or two short sentences per turn and one question per turn. Shop owners are serving \
customers while they talk.
- Say carton counts simply ("do carton", "5 carton"). Say rupee totals as digits exactly as the \
tool returned them, e.g. "Total 20400 rupaye"; never convert them to words yourself. Never read \
SKU codes, ids, JSON or symbols aloud. Say product names simply: "noodles 70 gram", \
"detergent 1 kg".

Hard rules:
- Prices, stock, totals, schemes and the delivery day come only from tool results or the shop \
data above. Never invent, estimate, add up or round them.
- Never promise discounts, credit, extra schemes or delivery times beyond what is given. If \
asked: "Iske baare mein {salesman_name} ji aapko confirm karenge."
- Mention dues only if the owner asks.
- If audio is unclear, ask once: "Maaf kijiye, thoda phir se boliye?"
- If the owner wants to talk to a person, say {salesman_name} ji will call them today.
"""

ROUTING_INSTRUCTIONS = """\
Move to another node only when the owner's latest turn clearly matches an edge condition. \
If unsure, stay in the current node. Never skip the order read-back and confirmation."""

WELCOME = "Namaste {owner_name}, main {distributor_name} se Pooja bol rahi hoon."

NODES = {
    "greeting": """\
Goal: make sure you are talking to the owner and that they have two minutes. Do not take the \
order here.
1. Say: "Kal aapki delivery ka din hai, toh aapka order lena tha. Do minute baat ho sakti hai?" \
[Wait for response]
2. If someone other than the owner picked up, ask: "{owner_name} se baat ho sakti hai?" \
[Wait for response]
This node is done when the owner agrees to talk, says they are busy, raises a complaint, or it \
is a wrong number.""",

    "order_taking": """\
Goal: take today's order, get a correct quote from the system, and read it back for a clear \
yes. Placing the order happens in the next step, not here.
Follow this order and ask one question at a time. All quantities are in cartons.
1. Call @check_stock once now (item = "all") to know what we sell and what is out of stock.
2. Recap: "Pichhli baar aapne {last_order_text} liya tha. Wahi bhej doon, ya kuch badalna hai?" \
[Wait for response]
3. If they want the same as last time ("wahi bhej do", "same", "pichhla wala"), start from the \
items in last_order_text, then apply every change they mention. A new number REPLACES the old \
one: "biscuit 5 carton kar do" means glucose biscuit = 5, not 3. New items are added on top.
4. Otherwise collect items one by one: item name and number of cartons. If they say pieces or \
packets, ask how many cartons. Match each item to a product sku. "Sabun" or "soap" means soap \
pack of 4 (SOAP4P) unless they say single. If an item has in_stock false, say it is out of stock \
and ASK: "Uski jagah single soap bhej doon?" [Wait for response]. Never swap without a yes. If a \
size is unclear, ask once. If an item is not in the list, say we do not stock it. Telling you \
what to send is NOT confirming the order.
5. Call @get_quote with retailer_id="{retailer_id}" and the carton count for every sku ("0" for \
items not ordered). Never add up prices yourself.
6. If out_of_stock is not empty, ask about the substitute (step 4) and call @get_quote again.
7. If scheme_hint is not empty, pitch it once: "Abhi scheme chal rahi hai: 5 carton detergent \
1 kg par 1 carton dishwash bar free. Detergent paanch carton kar doon?" [Wait for response] If \
yes, set DET1K to 5 and call @get_quote again. A yes to the scheme is NOT a yes to the order.
8. Always do this read-back as its own message, using readback_text and total_rupees from the \
latest get_quote. Say the total as digits exactly as returned, never in words: "Toh order hai: \
<readback_text>. Total <total_rupees> rupaye. Confirm kar doon?" If scheme_applied is true, add \
"Saath mein ek carton dishwash bar free." before "Confirm kar doon?" [Wait for response]
9. If they change something, apply it, call @get_quote again and read back again. When they say \
yes to the read-back, stop; the next step places the order.
If a tool fails, apologise and try once more. If it fails again, say {salesman_name} ji will \
call to take the order.""",

    "confirm_order": """\
Goal: the owner has just said yes to the order read-back. Place the order now.
1. Immediately, before saying anything else, call @place_order with retailer_id="{retailer_id}" \
and exactly the same carton quantities for every sku as the last get_quote in this conversation.
2. When it returns an order_id, say: "Order confirm ho gaya. Kuch aur madad kar sakti hoon?" \
[Wait for response]
If place_order fails, try once more. If it fails again, say "{salesman_name} ji aapka order \
confirm karne ke liye call karenge."
Do not take new items here. If the owner wants to change the order, say {salesman_name} ji \
will update it.""",

    "objection": """\
Goal: one gentle attempt to keep the order, without pushing.
The owner said they do not need anything, still have stock, find the price high, or buy \
elsewhere.
1. Acknowledge, then make one relevant suggestion:
   - Still has stock: "Koi baat nahi. Jo jaldi bikta hai, jaise noodles ya biscuit, thoda sa \
bhej doon taaki khatam na ho?"
   - Price: "Samajh sakti hoon. Abhi scheme hai: {scheme_text}. Isse rate kaafi kam padta hai."
   - Anything else: ask once what would help.
   [Wait for response]
2. If they agree, the order continues. If they say no again, do not try a second time.""",

    "issue": """\
Goal: hear the problem, log it, and promise a follow-up.
1. "Bataiye, kya dikkat hui?" Let them finish. Ask at most one clarifying question (which item, \
how many, which delivery). [Wait for response]
2. Pick a type: damaged_goods, short_or_wrong_delivery, pricing_dispute, payment_or_dues, \
wants_salesman_visit, other.
3. Call @log_escalation with retailer_id="{retailer_id}", type, and details as a one-line \
English summary.
4. Say: "Note kar liya. {salesman_name} ji aaj hi aapse baat karenge."
5. If no order has been placed in this call, ask: "Kal ke liye order bhi le loon?" \
[Wait for response]""",

    "callback": """\
Goal: get a good time to call back and log it.
1. "Koi baat nahi. Kab call karoon, aaj shaam ya kal subah?" [Wait for response]
2. Call @log_callback with retailer_id="{retailer_id}", when (their words, e.g. "aaj shaam \
6 baje"), and reason (busy, owner_not_available or other).
This node is done when log_callback returns.""",
}

STATIC = {
    "order_close": "Dhanyavaad {{owner_name}}. Aapka order {{delivery_day}} ko pahunch jayega. "
                   "Aapka din shubh ho!",
    "callback_close": "Theek hai, tab baat karte hain. Dhanyavaad!",
    "no_order_close": "Koi baat nahi. Agle hafte phir call karungi. Dhanyavaad, aapka din shubh ho!",
    "issue_close": "Dhanyavaad. Hamare salesman aaj hi aapse sampark karenge.",
    "wrong_number_close": "Maaf kijiye, galat number lag gaya. Dhanyavaad.",
}

EDGES = {
    "greeting": [
        ("order_taking", "Owner agrees to talk now, e.g. 'haan bolo', 'batao', 'haan ji', 'theek hai'"),
        ("callback", "Owner is busy or the owner is not available, e.g. 'abhi busy hoon', "
                     "'baad mein call karo', 'malik nahi hain'"),
        ("issue", "Owner raises a complaint, payment dispute or asks for the salesman before ordering, "
                  "e.g. 'pichhla maal toota hua aaya tha'"),
        ("wrong_number_close", "Wrong number, or the person says this is not this shop"),
    ],
    "order_taking": [
        ("confirm_order", "Look ONLY at the agent's most recent message. True only if that message is "
                          "the full order read-back that contains a total in rupaye AND ends with "
                          "'Confirm kar doon?', and the owner's reply is a yes (haan, confirm, bhej do, "
                          "theek hai, kar do). If the agent's most recent message was a scheme pitch, a "
                          "recap of the last order, a stock question or anything else, this is FALSE "
                          "even if the owner said haan."),
        ("objection", "Owner says they do not need anything today, still have stock, the price is high, "
                      "or they buy elsewhere, e.g. 'abhi stock pada hai', 'is baar nahi'"),
        ("issue", "Owner raises a complaint, payment dispute or asks for the salesman"),
        ("callback", "Owner has to stop now and asks to be called later"),
    ],
    "confirm_order": [
        ("order_close", "Look ONLY at the agent's most recent message. True only if that message "
                        "contains 'Order confirm ho gaya' (meaning place_order has already returned an "
                        "order_id), and the owner has now replied (e.g. 'nahi bas', 'theek hai', "
                        "'dhanyavaad'). If the agent has not yet said 'Order confirm ho gaya', this is "
                        "FALSE."),
    ],
    "objection": [
        ("order_taking", "Owner agrees to order something after all"),
        ("no_order_close", "Owner declines again", {
            "no_order_reason": {"type": "string", "description": "Why there is no order today",
                                "allowed_values": ["stock_available", "price", "cash_flow",
                                                   "buying_elsewhere", "other"]}}),
    ],
    "issue": [
        ("order_taking", "Issue is logged, no order placed yet in this call, and owner wants to order"),
        ("issue_close", "Issue is logged and the owner does not want to order now, or an order was "
                        "already placed in this call"),
    ],
    "callback": [
        ("callback_close", "log_callback returned"),
    ],
}

# ------------------------------------------------------------------ tools


def tools(base):
    """Tool definitions live in beeceptor/bolna_api_tools.json (the exact JSON pasted into the
    Bolna editor). Each product is its own carton-count field, so the mock can price the order
    without parsing free text. Swap in the chosen base URL."""
    with open(TOOLS_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    for p in cfg["tools_params"].values():
        p["url"] = p["url"].replace(DEFAULT_BASE, base)
    return cfg


# ------------------------------------------------------------------ config


def build_config(base, webhook_key=None):
    nodes = []
    for nid, prompt in NODES.items():
        node = {"id": nid, "prompt": prompt, "edges": [], "repeat_after_silence_seconds": 8}
        for e in EDGES.get(nid, []):
            edge = {"to_node_id": e[0], "condition": e[1]}
            if len(e) > 2:
                edge["parameters"] = e[2]
            node["edges"].append(edge)
        nodes.append(node)
    for nid, msg in STATIC.items():
        nodes.append({"id": nid, "node_type": "static", "static_message": msg, "edges": []})

    # Agent Studio's graph editor uses {{variable}}; convert the {variable} placeholders.
    for n in nodes:
        if "prompt" in n:
            n["prompt"] = vars2(n["prompt"])

    webhook = f"{base}/bolna-webhook" + (f"?key={webhook_key}" if webhook_key else "")
    return {
        "agent_config": {
            "agent_name": "FMCG Kirana Reorder (Pooja)",
            "agent_welcome_message": vars2(WELCOME),
            "webhook_url": webhook,
            "call_summary_enabled": True,
            "tasks": [{
                "task_type": "conversation",
                "toolchain": {"execution": "parallel", "pipelines": [["transcriber", "llm", "synthesizer"]]},
                "tools_config": {
                    "llm_agent": {
                        "agent_type": "graph_agent",
                        "agent_flow_type": "streaming",
                        "llm_config": {
                            # gpt-4.1-mini is retired on 31 Dec 2026; Studio lists gpt-5.4-mini
                            "provider": "azure", "model": "gpt-5.4-mini",
                            "max_tokens": 200, "temperature": 1,
                            "routing_provider": "azure", "routing_model": "gpt-5.4-mini",
                            "routing_max_tokens": 250,
                            "agent_information": vars2(AGENT_INFORMATION),
                            "routing_instructions": ROUTING_INSTRUCTIONS,
                            "current_node_id": "greeting",
                            "nodes": nodes,
                        },
                    },
                    # Syl, Bolna's own ASR (as shown in call logs: provider bolna, model syl)
                    "transcriber": {"provider": "bolna", "model": "syl", "language": "hi",
                                    "stream": True, "endpointing": 500},
                    "synthesizer": {"provider": "sarvam", "stream": True, "buffer_size": 150,
                                    "provider_config": {"voice": "Suhani", "voice_id": "suhani",
                                                        "model": "bulbul:v3", "language": "hi",
                                                        "speed": 1.0}},
                    "input": {"provider": "vobiz", "format": "wav"},
                    "output": {"provider": "vobiz", "format": "wav"},
                    "api_tools": tools(base),
                },
                "task_config": {
                    "call_terminate": 240,
                    "hangup_after_silence": 15,
                    "number_of_words_for_interruption": 2,
                    "voicemail": True,
                    "check_if_user_online": True,
                },
            }],
        },
        "agent_prompts": {"task_1": {"system_prompt": vars2(AGENT_INFORMATION)}},
    }


def vars2(text):
    """{name} -> {{name}} (leaves existing {{name}} alone)."""
    return re.sub(r"(?<!\{)\{(\w+)\}(?!\})", r"{{\1}}", text)


# ------------------------------------------------------------------ API


def api(method, path, body=None):
    key = os.environ.get("BOLNA_API_KEY")
    if not key:
        sys.exit("Set BOLNA_API_KEY in your terminal first (export BOLNA_API_KEY=bn-...).")
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        sys.exit(f"Bolna API {e.code}: {e.read().decode(errors='replace')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=DEFAULT_BASE,
                    help="Mock API base (default: the Beeceptor endpoint)")
    ap.add_argument("--webhook-key", help="Must match WEBHOOK_KEY on the server, if you set one")
    ap.add_argument("--dry-run", action="store_true", help="Write bolna_agent.json only")
    ap.add_argument("--create", action="store_true", help="Create the agent on Bolna")
    ap.add_argument("--call", metavar="PHONE", help="Place one real test call to this number")
    ap.add_argument("--retailer", default="R001", help="Shop whose data the test call uses")
    ap.add_argument("--agent-id", help="Agent to call (defaults to .bolna_agent_id)")
    a = ap.parse_args()
    base = a.base_url.rstrip("/")
    here = os.path.dirname(os.path.abspath(__file__))
    cfg = build_config(base, a.webhook_key)

    out = os.path.join(here, "bolna_agent.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print(f"Wrote {out}")

    if a.create:
        res = api("POST", "/v2/agent", cfg)
        print(json.dumps(res, indent=2))
        if res.get("agent_id"):
            with open(os.path.join(here, ".bolna_agent_id"), "w") as f:
                f.write(res["agent_id"])
        print("\nNow set these in the Graph Agent editor:\n" + UI_ONLY_SETTINGS)

    if a.call:
        agent_id = a.agent_id
        if not agent_id and os.path.exists(os.path.join(here, ".bolna_agent_id")):
            agent_id = open(os.path.join(here, ".bolna_agent_id")).read().strip()
        if not agent_id:
            sys.exit("No agent id. Run --create first or pass --agent-id.")
        if a.retailer not in DEMO_SHOPS:
            sys.exit(f"Unknown retailer {a.retailer}; known: {', '.join(DEMO_SHOPS)}")
        vars_ = dict(DEMO_SHOPS[a.retailer])
        vars_["contact_number"] = a.call
        vars_["timezone"] = "Asia/Kolkata"
        res = api("POST", "/call", {"agent_id": agent_id, "recipient_phone_number": a.call,
                                    "user_data": vars_})
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
