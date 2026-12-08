# Home Master Chef

A chat assistant that suggests recipes from our own scanned cookbooks, for any occasion, and walks
through them step by step. The household's dietary rules are **hard filters**: a recipe that breaks
them is never shown.

## How it works

1. **Render.** Every page of every PDF in `C:\Home Master Chef Library` becomes a JPEG. Two-page
   spreads are split into left and right pages.
2. **Read.** Claude reads each page image (plus the next one, for recipes that run over) and returns
   structured recipes: title, book, printed page, cuisine, course, occasions, ingredients, steps,
   and allergen flags. The pages are scanned with no text in them, so Claude reads the images
   directly, which also gets fractions like ½ right. This runs through the Message Batches API at
   half price.
3. **Screen.** Each recipe is checked against [`hmc/rules.py`](hmc/rules.py) for two audiences:
   *both of us* (Tish's allergies apply) and *Cliff only*. Each recipe is marked **safe**, **swap**
   (safe once required swaps are made, such as vegetable oil to avocado oil) or **blocked**. Claude's
   own allergen flags are added on top, so either one can block a recipe.
4. **Chat.** `streamlit run app.py` opens a chat window. Claude searches the library through tools
   that never return blocked recipes. It applies the swaps, passes on label cautions (mayonnaise,
   Worcestershire, fish sauce...) and cites the book and page. Each reply is scanned again before
   you see it.

### The rules (edit `hmc/rules.py`, then run `python -m hmc.ingest rescreen`)

* **Tish's allergies (when she's eating):** soy, shellfish, sunflower, safflower, eggplant,
  cucumber, almonds.
* **Everyone:** no beef, veal, lamb, mutton, goat or pork, so the proteins are poultry and fish.
  Shellfish only when Cliff cooks for himself.
* **Oils:** avocado or olive only, with sesame oil in moderation. Other oils, shortening, margarine
  and lard are swapped.
* **Sourcing:** grass-fed butter and ghee (Irish or New Zealand, A2), wild-caught fish, free-range,
  organically fed, antibiotic- and hormone-free, air-chilled chicken, organic whole foods.

## Setup (Windows)

```powershell
cd "C:\Home Master Chef App"       # wherever you cloned this repo
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Claude credentials: `ant auth login` (browser sign-in to a Claude Console account), or set
an API key from <https://platform.claude.com/settings/keys>:

```powershell
setx ANTHROPIC_API_KEY "sk-ant-..."   # then open a new terminal
```

If you also use Claude Code and it warns that its own `/login` is expiring, run `/login` there first,
so it doesn't switch to this Console sign-in and bill the Console account.

## Build the recipe library

```powershell
python -m hmc.ingest scan              # lists the PDFs it found
python -m hmc.ingest render            # page images into .\data\pages (free, takes a while)
python -m hmc.ingest sample --pages 6  # reads 6 random pages now and estimates the full cost
python -m hmc.ingest submit            # sends the rest as batches (half price)
python -m hmc.ingest collect           # run again later until nothing is pending (usually under an hour)
python -m hmc.ingest stats
```

Pages that fail are retried once on the next `submit`.

**Cost:** the library is about 1,720 PDF pages (more images once spreads are split). With Claude
Opus 5.5 at batch prices, expect very roughly $50 to $100 for the one-time read. `sample` prints a
real estimate from your own pages before you commit. To use a cheaper model for the one-time read,
set `HMC_EXTRACT_MODEL=claude-sonnet-5-5` first.

## Adding new books

Scan the new cookbook to a PDF and save it anywhere inside `C:\Home Master Chef Library`. Then either:

* double-click **Add New Books.bat** in the app folder. It finds the new PDFs, turns their pages into
  images, shows how many pages there are and what reading them will cost, and asks before spending
  anything. Then it waits for the results, retries any failed pages once, and prints the new totals.
* or, in the chat app, open **📚 Add new books** in the sidebar and click **Check for new books**,
  then **Read N new pages**. Keep the window open while it works, usually 20 to 60 minutes. If it
  closes, click again and it picks up where it left off.

Only pages that have never been read are sent to Claude, so you only pay for new pages (about
2.5 cents a page). A PDF that you move or rename is recognised as a book already in the library and
is not read again.

The same thing from a terminal: `python -m hmc.ingest update`.

## Chat

Double-click **Start Home Master Chef.bat**, or run:

```powershell
streamlit run app.py
```

Pick **Both of us** or **Just me** in the sidebar, then ask things like *"A cozy French dinner for
six on Saturday"*, *"Something Gujarati-inspired with fish for a weeknight"*, or *"Walk me through
the coq au vin one step at a time."*

## Settings

Environment variables: `HMC_LIBRARY_DIR`, `HMC_DATA_DIR`, `HMC_CHAT_MODEL`, `HMC_EXTRACT_MODEL`
(see `hmc/config.py`).

## Tests

```powershell
python -m pytest
```
