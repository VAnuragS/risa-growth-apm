import json

import streamlit as st

from growth import copilot, ui

E = ui.engine()
asof = ui.as_of()

provider = copilot.available_provider()
ui.page_header("Growth Analyst & Copilot",
               f"Answers come from tool calls against the live database (snapshot {asof:%d %b %Y}). "
               "It can propose tasks and campaign changes; nothing is saved until you confirm.")
if provider == "builtin":
    st.caption("Running the **built-in analyst**: no API key or external AI. It recognises the question type, runs the same data tools "
               "the dashboard uses, and writes the answer from them. Add `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` to switch to an LLM.")

st.session_state.setdefault("chat", [])          # [{"role","content","tools"}]
st.session_state.setdefault("pending", [])       # proposals awaiting confirmation

SUGGESTIONS = [
    "Which campaigns should we scale, change or stop, and why?",
    "Why did we miss the visitor goal? Where is the biggest leak in the funnel?",
    "Compare Paid Social and College Partnerships on cost per visitor and show rate.",
    "If we move ₹30,000 from paid social to college partnerships in the 2027 plan, what happens?",
    "What share of our visitors are from Bengaluru colleges?",
    "Create a task for Arjun to cut cold paid-social prospecting by next Friday.",
    "How is Creator Partners doing?",
    "Are we on track? Forecast as of 25 Mar",
    "Where is the money going?",
]

c1, c2 = st.columns([4, 1])
with c2:
    if st.button("Clear chat", width="stretch"):
        st.session_state["chat"], st.session_state["pending"] = [], []
        st.rerun()
with c1:
    st.caption(f"Mode: **{copilot.PROVIDER_LABEL[provider]}** · try one:")
cols = st.columns(3)
clicked = None
for i, q in enumerate(SUGGESTIONS):
    if cols[i % 3].button(q, key=f"sugg_{i}", width="stretch"):
        clicked = q

for m in st.session_state["chat"]:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        if m.get("tools"):
            with st.expander(f"🔧 {len(m['tools'])} tool call(s) behind this answer"):
                for t in m["tools"]:
                    st.markdown(f"**{t['name']}** `{json.dumps(t['args'], default=str)}`")
                    st.code(t["result_preview"], language="json")

prompt = st.chat_input("Ask about performance, problems, or what to do next...") or clicked
if prompt:
    with st.chat_message("user"):
        st.markdown(prompt)
    history = [{"role": m["role"], "content": m["content"]} for m in st.session_state["chat"]][-12:]
    ctx = copilot.ToolContext(E, asof, pending=st.session_state["pending"])
    with st.chat_message("assistant"):
        with st.spinner("Analysing live data..."):
            try:
                reply = copilot.chat(ctx, history, prompt)
                text, tools = reply.text, reply.tool_calls
            except Exception as e:
                text, tools = f"⚠️ {e}", []
        st.markdown(text)
    st.session_state["chat"].append({"role": "user", "content": prompt})
    st.session_state["chat"].append({"role": "assistant", "content": text, "tools": tools})
    st.rerun()

# ------------------------------------------------------------------ proposals awaiting confirmation
if st.session_state["pending"]:
    st.markdown("---")
    st.markdown("#### Actions proposed by the copilot")
    for p in list(st.session_state["pending"]):
        a, b, c = st.columns([6, 1, 1])
        a.info(f"**{p['id']}** · {p['summary']}")
        if b.button("Confirm", key=f"ok_{p['id']}", type="primary"):
            msg = copilot.apply_proposal(p)
            st.session_state["pending"].remove(p)
            st.session_state["chat"].append({"role": "assistant", "content": f"✅ Confirmed by you: {msg}."})
            st.rerun()
        if c.button("Reject", key=f"no_{p['id']}"):
            st.session_state["pending"].remove(p)
            st.session_state["chat"].append({"role": "assistant", "content": f"❌ You rejected proposal {p['id']}; nothing was changed."})
            st.rerun()
