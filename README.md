# Agentic Component Alternate Finder

Find a safe substitute when an electronic part goes end-of-life, out of stock, or onto a long lead time. The agent ranks candidate alternates using distributor price, stock, and lead-time data, and grounds each recommendation in the candidate's datasheet.

## The Problem

Engineers and buyers who need a drop-in replacement have to cross-check parametric specs across datasheets and compare price, stock, and lead time across distributors. That work is manual and easy to get wrong. The serious failure is a false-positive equivalence: recommending a part that is not actually a safe substitute. This project treats that as a first-class risk. Low-confidence matches are flagged for human review instead of forcing a verdict on every candidate.

## What It Does

You provide a target part. The agent returns a ranked list of alternates, each with a cited, human-readable justification and an explicit confidence flag.

1. Generate candidate alternates from distributor and pricing data.
2. Extract structured parametric specs from each candidate's datasheet and compare them with the target part. Datasheets are messy PDFs, so the pipeline chooses structured extraction or embedding-based retrieval per section.
3. Score each candidate on price, stock, and lead time alongside match confidence.
4. Return the ranked list, and abstain or flag a match for human review when confidence is low rather than guessing.

Version 1 runs on sample fixture data (DigiKey-style pricing JSON) instead of live distributor APIs, and starts with one or two component categories.

## Setup

1. Install uv if you don't have it yet: https://docs.astral.sh/uv/getting-started/installation/

2. Clone this repository (or download the zip and extract it).

3. Create a `.env` file from the template and add your API key:

       cp .env.example .env

4. Install dependencies:

       uv sync

5. Start Jupyter:

       uv run jupyter notebook

## Notebooks

- `notebooks/01-setup.ipynb` - smoke test that confirms your environment works
- `notebooks/02-rag.ipynb` - a minimal RAG baseline you can adapt to your own data

## Data

Put your project data in the `data/` folder. See `notebooks/02-rag.ipynb` for how to load it.
