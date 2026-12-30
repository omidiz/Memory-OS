# Memory OS

[فارسی](README.fa.md)

Search your images, documents, videos and voice messages by describing them in everyday Persian. Everything runs on your
own computer, on the CPU.

> اون تصویری که چند ماه پیش ذخیره کرده بودم و درباره ارتباط نورون‌ها با یکدیگر بود رو پیدا کن

![A Persian request and the screenshot it found](docs/search.png)

- **Finds by content.** It reads the Persian and English text in your images, and also matches what a picture looks
  like, so a photo without any text can be found by its description.
- **Reads documents.** PDF (scanned ones too), Word, Markdown and text files are found by their words or their meaning,
  at the right page. "کرایه خونه" finds the contract that says "اجارهٔ آپارتمان".
- **Watches videos and listens to recordings.** "ویدئویی که توش دربارهٔ کانال سوئز حرف می‌زد" opens the right video at the
  right moment. It understands what is said in Persian, what is seen and what is written on the screen.
- **Understands time.** "پارسال تابستون", "اسفند ۱۴۰۳" and "چند ماه پیش" move pictures from that time up. A date in the
  query hides nothing, because the dates of copied files are often wrong. The date menu does filter.
- **Handles real Persian spelling.** Arabic ي and ك, half-spaces, vowel marks and both sets of digits all match.
- **Shows why.** The words that matched are marked under each result.
- **Keeps itself up to date.** New, changed and deleted files are noticed while the app is open.
- **Helps you look around.** Browse by Persian month or by category (people, nature, food, chats, receipts), find
  look-alikes, and see which images are copies of each other. It never deletes anything.

This is an early version. Browser history and installers are [planned](#roadmap).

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

The first start downloads the models, about 0.7 GB. After that no network is needed. Indexing takes one to two seconds
per image or scanned page, runs in the background, and continues where it stopped. An index from an earlier version is
upgraded by itself.

The first video or recording with sound downloads the speech model as well, another 0.8 GB. Reading a video takes about
half of its length, so pictures and documents go first. Only the first four hours of a file are read. Videos play in the
page if your browser knows their format; otherwise it shows you the file and the minute.

| Command | |
|---|---|
| `memory-os search "رسید پرداخت ماه پیش"` | search in the terminal |
| `memory-os index` | read new files without the web app |
| `memory-os status` | folders, counts, files that failed |
| `memory-os forget PATH` | erase a file or folder from the index and never read it again |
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
- `forget` erases the text, vectors and thumbnail from disk. The path is kept, so that the file is not read again.
- **The index is not encrypted.** Anyone who can read your account's files can read it. Use full-disk encryption.

## How well does it work?

| Task | Result |
|---|---|
| Find one photo among 3,600 from an everyday Persian request | in the first 10 results 83% of the time, first 51% |
| The same request without Memory OS's query parsing | 53% and 22% |
| Find a screenshot from a request (16 requests, 170 images) | in the first 5 every time, first 81% |
| Find a note by a request that avoids its words, among 3,000 other texts and 170 images | in the first 10 53 to 87% of the time |
| Find a talk among 24 videos and recordings and 170 images, in other words than were said (30 requests) | first 87% of the time, always at the right moment |
| Find one of 116 photos shown in videos by its description | first 78% of the time, in the first 5 94% |
| Words heard correctly in Persian YouTube talks | about 80% |
| Read Persian PDF text in the right order | 97% of words (PDFium alone: 38%) |
| Words read correctly in Persian and English test screenshots | 99.5% (Tesseract: 75.5%) |
| Time per search | about 0.1 s on 2 CPU threads |

The screenshots, notes, PDFs and videos were made for the test and are clean. Real libraries have not been measured yet.

Method, more numbers and limits: [docs/benchmarks.md](docs/benchmarks.md).

## How it works

```
folders ─► scan (SHA-256) ─► SigLIP 2: looks of images, scenes ┐
                         ├─► Whisper: speech with times ───────┤
                         └─► text: Ketab OCR, PDF, Word, notes ┤
                                └─► E5: meaning of text ───────┤─► one SQLite file
                                                               │
request ─► time + kind + description + keywords ───────────────┴─► words + meaning or looks ─► results
```

| | |
|---|---|
| `text_fa.py`, `query_dates.py`, `search/query.py` | Persian spelling, time expressions, request parsing |
| `ingest/` | watching and scanning folders, reading documents and videos, processing |
| `models/` | the image, text and speech models and OCR behind small interfaces |
| `search/` | vectors, keywords and their fusion; copies, categories, timeline |
| `api.py`, `web/` | the local web app |

## Development

```bash
uv sync && uv run pytest && uv run ruff check .
```

The tests use small stand-ins for the models and need no download.

## Roadmap

1. Browser history, an MCP server, installers
2. Links between items, and question answering over them, if they prove useful

## License

MIT. The models are downloaded separately: [SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-224) and
[Ketab OCR](https://github.com/iw4p/ketab-ocr) (Apache-2.0), and
[multilingual E5](https://huggingface.co/intfloat/multilingual-e5-small) (MIT). Speech is recognised by
[Whisper large-v3-turbo Persian](https://huggingface.co/givia/whisper-large-v3-turbo-persian) by givia (CC BY 4.0), in the
[int8 conversion](https://huggingface.co/Abol0pati/whisper-large-v3-turbo-persian-ct2) of the Sokhan project. Videos are
read with [PyAV](https://github.com/PyAV-Org/PyAV) (BSD-3-Clause), whose packages contain FFmpeg (LGPL-3.0). The web page uses the
[Vazirmatn](https://github.com/rastikerdar/vazirmatn) typeface (OFL-1.1).
