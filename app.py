"""Home Master Chef chat window.  Run:  streamlit run app.py"""
import anthropic
import streamlit as st

from hmc import db, ingest
from hmc.assistant import Chat

st.set_page_config(page_title="Home Master Chef", page_icon="🍳")
st.title("🍳 Home Master Chef")


@st.cache_resource
def client():
    return anthropic.Anthropic()


conn = db.connect()
stats = db.stats(conn)

with st.sidebar:
    who = st.radio("Who's eating?", ["Both of us (Tish's allergies apply)", "Just me, Cliff"], index=0)
    audience = "both" if who.startswith("Both") else "cliff"
    st.caption(f"{stats['recipes']:,} recipes from {stats['books']} books · "
               f"{stats['allowed_for_both']:,} safe for Tish")
    if st.button("New conversation"):
        st.session_state.pop("chat", None)

    with st.expander("📚 Add new books"):
        st.caption("Scan new cookbooks into the library folder as PDFs, then click below. Only pages that "
                   "have never been read are sent to Claude, so you only pay for new pages.")
        if st.button("Check for new books", use_container_width=True):
            with st.status("Looking for new books...", expanded=True) as status:
                new, n, cost = ingest.prepare_update(conn, log=status.write)
                status.update(label=f"Found {len(new)} new book(s)", state="complete")
            st.session_state["pending_update"] = (n, cost)
        n, cost = st.session_state.get("pending_update", (0, 0.0))
        running = ingest.pending_batches(conn)
        if n or running:
            label = (f"Read {n:,} new pages (about ${cost:,.2f})" if n
                     else "Finish reading (results still coming in)")
            if n:
                st.write(f"**{n:,} new pages** are ready. Reading them costs about **${cost:,.2f}**.")
            if st.button(label, type="primary", use_container_width=True):
                with st.status("Reading new pages. This usually takes 20 to 60 minutes; keep this window "
                               "open (if it closes, click again to pick up where it left off).",
                               expanded=True) as status:
                    res = ingest.finish_update(conn, client(), log=status.write)
                    status.update(label=f"Added {res.recipes_added:,} recipes from {res.pages_read:,} pages",
                                  state="complete")
                st.session_state.pop("pending_update", None)
                st.success(f"Library now has {res.stats['recipes']:,} recipes "
                           f"({res.stats['allowed_for_both']:,} safe for Tish).")
        elif "pending_update" in st.session_state:
            st.info("Everything in the library has already been read.")

chat: Chat = st.session_state.setdefault("chat", Chat(audience=audience))
if chat.audience != audience:  # switching who's eating starts fresh so old suggestions can't leak through
    chat = st.session_state["chat"] = Chat(audience=audience)
    st.info("Started a new conversation for the new guest list.")
if stats["recipes"] == 0:
    st.warning("The recipe library is empty. Run the steps in README.md to index the cookbooks first.")

for role, text in chat.transcript:
    st.chat_message(role).markdown(text)

if prompt := st.chat_input("What's the occasion?"):
    st.chat_message("user").markdown(prompt)
    with st.chat_message("assistant"), st.spinner("Looking through the cookbooks..."):
        try:
            reply = chat.send(client(), conn, prompt)
        except anthropic.AuthenticationError:
            reply = "I couldn't sign in to Claude. Check ANTHROPIC_API_KEY (see README.md)."
        except anthropic.APIConnectionError:
            reply = "I couldn't reach Claude. Check the internet connection and try again."
        except anthropic.APIStatusError as e:
            reply = f"Claude returned an error ({e.status_code}). Please try again in a moment."
        st.markdown(reply)
