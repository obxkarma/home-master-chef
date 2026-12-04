"""Home Master Chef chat window.  Run:  streamlit run app.py"""
import anthropic
import streamlit as st

from hmc import db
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
