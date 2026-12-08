"""Paths and model settings. Override any of these with environment variables."""
import os
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent

# Where the cookbook PDFs live (searched recursively).
LIBRARY_DIR = Path(os.environ.get("HMC_LIBRARY_DIR", r"C:\Home Master Chef Library"))

# Local working data: page images, the recipe database, batch bookkeeping.
DATA_DIR = Path(os.environ.get("HMC_DATA_DIR", REPO_DIR / "data"))
PAGES_DIR = DATA_DIR / "pages"
DB_PATH = DATA_DIR / "recipes.sqlite3"

# Claude models. Extraction reads every page once; chat runs per conversation.
CHAT_MODEL = os.environ.get("HMC_CHAT_MODEL", "claude-opus-5-5")
EXTRACT_MODEL = os.environ.get("HMC_EXTRACT_MODEL", "claude-opus-5-5")

# Page rendering. Long side in pixels; Claude downsizes anything much larger anyway.
RENDER_LONG_SIDE = int(os.environ.get("HMC_RENDER_LONG_SIDE", "1500"))
JPEG_QUALITY = int(os.environ.get("HMC_JPEG_QUALITY", "75"))
# A PDF page wider than this ratio (width / height) is a two-page spread and is split in half.
SPREAD_RATIO = 1.15

# Requests per extraction batch (keeps each batch well under the 256 MB limit).
BATCH_CHUNK = int(os.environ.get("HMC_BATCH_CHUNK", "250"))

# Measured cost of reading one page image with Message Batches (Dec 2026: $85.85 for 3,426 pages).
EST_COST_PER_PAGE = float(os.environ.get("HMC_EST_COST_PER_PAGE", "0.025"))
# How often the one-click update checks on running batches, in seconds.
POLL_SECONDS = int(os.environ.get("HMC_POLL_SECONDS", "60"))
