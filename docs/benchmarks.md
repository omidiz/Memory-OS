# Benchmarks

Measured on 30 December 2026 on a 4-core x86-64 cloud machine without a GPU, with 2 threads. Every number can be
reproduced with the scripts in [`eval/`](../eval).

## Finding photos by a Persian description

[Crossmodal-3600](https://google.github.io/crossmodal-3600/) (CC BY 4.0): 3,600 photos with captions written by Persian
speakers. Each caption is a query and only its own photo counts as correct, so the scores are strict: many photos in
the set look alike.

`eval/retrieval.py`, all 3,600 photos, the same 700 captions in each row:

| Query | R@1 | R@5 | R@10 | MRR |
|---|---|---|---|---|
| English caption, plain model | 57.9 | 83.3 | 88.9 | 0.690 |
| Persian caption, plain model | 46.0 | 70.7 | 77.7 | 0.574 |
| Persian caption, **centred** (below) | 52.0 | 76.1 | 83.1 | 0.633 |
| Everyday request, centred, not parsed | 21.7 | 44.0 | 53.3 | 0.324 |
| Everyday request, centred, **parsed**: what the app does | 51.1 | 75.7 | 82.7 | 0.627 |

The English row uses its own 700 captions. With 2,000 captions the plain Persian row is 47.8 / 73.0 / 80.7.

"Everyday request" wraps the caption: «اون عکسی که چند ماه پیش ذخیره کرده بودم و دربارهٔ … بود رو پیدا کن». Passing that
sentence to the model as it is loses a third of the correct answers. Parsing recovers nearly all of them.

### Which model file

300 photos and all their 600 Persian captions, plain model:

| Model | Precision (image / text) | R@1 | R@10 | Download |
|---|---|---|---|---|
| SigLIP 2 B/16-224 | int8 / int8 | 35.5 | 70.5 | 0.38 GB |
| **SigLIP 2 B/16-224** | **q4 / q4f16** | 72.5 | 96.5 | 0.51 GB |
| SigLIP 2 So400m/14-224 | q4 / q4f16 | 81.0 | 97.8 | 1.1 GB |

- The ready-made int8 files lose half of the first places. In a small check on 60 photos, both the image and the text
  half were damaged, while q4 matched fp32 (R@1 90 to 93).
- So400m is clearly better at R@1, but took 3.9 s per photo with one thread on a busy machine. It is a candidate for
  an optional "quality" mode.

### Centring

A Persian query is close to *every* picture with Persian writing on it. In a library of 150 photos and 20 screenshots,
80% of the top five for short photo queries ("گربه روی مبل", "ماشین قرمز", …) were unrelated screenshots. The app
subtracts part of the average vector of 24 typical phrases from each query:

| Share subtracted | Unrelated screenshots in the top 5 | Photos R@1 / R@5 | Screenshots found in the top 5 |
|---|---|---|---|
| 0 | 80% | 70 / 87 | 16 of 16 |
| **0.5** | 20% | 84 / 99 | 16 of 16 |
| 0.8 | 2% | 85 / 99 | 14 of 16 |

## Reading screenshots

`eval/screens.py` draws 40 screenshots with invented content: chats, articles, forms and code, light and dark, three
fonts, 13 and 18 px. `eval/ocr.py` compares words regardless of their order, since that is what search needs.

| | Word recall | Word precision | Character errors |
|---|---|---|---|
| **Ketab OCR v10, read box by box** | 99.5% | 99.5% | 0.4% |
| Tesseract 5.3 `fas+eng`, image doubled | 75.5% | 87.4% | 25.6% |

These images are clean, so expect more errors on real ones, above all with small print, photos of paper and
handwriting, which has not been tested. In photos, textures are sometimes read as a few stray letters.

## The whole pipeline

`eval/end_to_end.py`: 150 photos and 20 screenshots in one index. The 16 screenshot requests were written by hand to
sound natural, and about half avoid the words on the screen. The photo requests are captions in an everyday sentence.

| Requests for | Ranking | R@1 | R@5 | R@10 |
|---|---|---|---|---|
| screenshots (16) | **both** | 75% | 100% | 100% |
| | text only | 75% | 100% | 100% |
| | image only | 31% | 44% | 69% |
| photos (150) | **both** | 84% | 99% | 99% |
| | text only | 0% | 0% | 0% |
| | image only | 84% | 99% | 99% |

Neither half can do the other's work, and joining them costs nothing. That took a fix: with a weight in proportion to
the share of query words found, a single shared word pushed wrong images up. The weight now falls with the cube of
that share. It was chosen on half of the photo requests; on the other half R@1 rose from 41% to 71% (before centring).

## Speed and memory

`eval/speed.py`, 2 threads, each step in a fresh process:

| Step | Median | 95th percentile | Memory |
|---|---|---|---|
| Image vector (q4) | 440 ms | 450 ms | 135 MB |
| OCR, photo | 202 ms | 391 ms | 192 MB |
| OCR, screenshot 900×420 | 438 ms | 494 ms | 264 MB |
| OCR, screenshot 1920×1080 | 1103 ms | 1157 ms | 574 MB |
| Query vector (q4f16) | 152 ms | 168 ms | 738 MB |
| Search in 100,000 vectors | 14 ms | 38 ms | + 307 MB for the vectors |

A whole search in the 170-image index took 170 ms (median) and 200 ms (95th percentile), measured while another
benchmark was running. Loading the text model takes about 4 s, which the web app does at start.

A vector takes 3 KB, so 10,000 images need about 31 MB, plus their thumbnails.

## Limits

- 16 screenshot requests are few: one more or less changes a score by 6 points. The person who wrote them also knew
  the screenshots.
- The text weight and the centring share were chosen on this small library, which the pipeline table also uses. The
  3,600-photo table was not used to choose them.
- Nobody has yet measured a real personal library. That is the test that counts.
