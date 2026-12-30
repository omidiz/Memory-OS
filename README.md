# Memory OS

[فارسی](README.fa.md)

Search your images and screenshots by describing them in everyday Persian. Everything runs on your own computer, on
the CPU.

> اون تصویری که چند ماه پیش ذخیره کرده بودم و درباره ارتباط نورون‌ها با یکدیگر بود رو پیدا کن

![A Persian request and the screenshot it found](docs/search.png)

- **Finds by content.** It reads the Persian and English text in your images, and also matches what a picture looks
  like, so a photo without any text can be found by its description.
- **Understands time.** "پارسال تابستون", "اسفند ۱۴۰۳" and "چند ماه پیش" move pictures from that time up. A date in the
  query hides nothing, because the dates of copied files are often wrong. The date menu does filter.
- **Handles real Persian spelling.** Arabic ي and ك, half-spaces, vowel marks and both sets of digits all match.
- **Shows why.** The words that matched are marked under each result.
- **Finds look-alikes and exact copies.**

This is an early version for images only. Documents, video and browser history are [planned](#roadmap).

## Install

You need [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org) 22 or later (only to build the web page).

```bash
git clone https://github.com/omidiz/Memory-OS.git && cd Memory-OS
```

```bash
npm --prefix web ci && npm --prefix web run build
```

```bash
uv tool install .
```

Then add a folder and open the app:

```bash
memory-os add ~/Pictures
```

```bash
memory-os serve
```

The first start downloads the models, about 0.5 GB. After that no network is needed. Indexing takes one to two seconds
per image, runs in the background, and continues where it stopped.

| Command | |
|---|---|
| `memory-os search "رسید پرداخت ماه پیش"` | search in the terminal |
| `memory-os index` | read new images without the web app |
| `memory-os status` | folders, counts, files that failed |
| `memory-os forget PATH` | erase an image or folder from the index and never read it again |
| `memory-os purge` | delete the whole index |

<details>
<summary>Docker</summary>

A container sees only the folders you mount, and cannot open your file manager.

```bash
docker build -t memory-os .
```

```bash
docker run --name memory-os -p 127.0.0.1:8765:8765 -v memory-os:/data -v ~/Pictures:/pictures:ro memory-os
```

Open the link it prints and add the folder `/pictures`.
</details>

## Privacy

An index of your screenshots holds passwords, bank cards and private chats, so:

- Nothing is uploaded and there is no telemetry. The only network use is the one-time model download from Hugging Face.
- Your files are only read. Memory OS never changes, moves or deletes them.
- The web app listens on `127.0.0.1`, opens only with the private link printed at each start, and refuses requests from
  other sites.
- `forget` erases the text, vector and thumbnail from disk. The path is kept, so that the image is not read again.
- **The index is not encrypted.** Anyone who can read your account's files can read it. Use full-disk encryption.

## How well does it work?

| Task | Result |
|---|---|
| Find one photo among 3,600 from an everyday Persian request | in the first 10 results 83% of the time, first 51% |
| The same request without Memory OS's query parsing | 53% and 22% |
| Find a screenshot from a request (16 requests, 170 images) | in the first 5 every time, first 75% |
| Words read correctly in Persian and English test screenshots | 99.5% (Tesseract: 75.5%) |
| Time per search | about 0.2 s on 2 CPU threads |

The screenshots are synthetic and clean. Real libraries have not been measured yet.

Method, more numbers and limits: [docs/benchmarks.md](docs/benchmarks.md).

## How it works

```
folders ─► scan (SHA-256) ─► SigLIP 2 image vector ─┐
                         └─► Ketab OCR text ────────┤─► one SQLite file
                                                    │
request ─► time + description + keywords ───────────┴─► keyword rank + image rank ─► RRF ─► results
```

| | |
|---|---|
| `text_fa.py`, `query_dates.py`, `search/query.py` | Persian spelling, time expressions, request parsing |
| `ingest/` | scanning folders, dates, processing |
| `models/` | the image model and OCR behind two small interfaces |
| `search/` | vectors, keywords and their fusion |
| `api.py`, `web/` | the local web app |

## Development

```bash
uv sync && uv run pytest && uv run ruff check .
```

The tests use small stand-ins for the models and need no download.

## Roadmap

1. PDF and notes, near-duplicates, timeline, watching folders for changes
2. Video: search by scene and speech, opening at the right moment
3. Browser history, an MCP server, installers
4. Links between items, and question answering over them, if they prove useful

## License

MIT. The models are downloaded separately: [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) and
[Ketab OCR](https://github.com/iw4p/ketab-ocr), both Apache-2.0. The web page uses the
[Vazirmatn](https://github.com/rastikerdar/vazirmatn) typeface (OFL-1.1).
