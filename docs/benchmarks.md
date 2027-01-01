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
| screenshots (16) | **all together** | 81% | 100% | 100% |
| | words only | 75% | 100% | 100% |
| | looks only | 31% | 44% | 69% |
| photos (150) | **all together** | 83% | 99% | 99% |
| | words only | 0% | 0% | 0% |
| | looks only | 84% | 99% | 99% |

Neither half can do the other's work, and joining them costs next to nothing. That took a fix: with a weight in
proportion to the share of query words found, a single shared word pushed wrong images up. The weight now falls with
the cube of that share. It was chosen on half of the photo requests; on the other half R@1 rose from 41% to 71%
(before centring).

## Finding text by its meaning

`eval/text_retrieval.py`: 200 Persian questions from [MIRACL](https://huggingface.co/datasets/miracl/miracl)
(Apache-2.0) among 3,073 passages of Persian Wikipedia, which include the wrong passages people judged for the same
questions.

| Ranking | R@1 | R@5 | R@10 | Time per passage | Download |
|---|---|---|---|---|---|
| Keywords (BM25) | 37.0 | 80.5 | 93.5 | | |
| e5-small, fp32 | 57.5 | 92.5 | 99.0 | 42 ms | 0.49 GB |
| **e5-small, q4f16** | 52.5 | 93.0 | 99.5 | 38 ms | 0.21 GB |
| e5-small, int8 | 52.5 | 89.5 | 98.0 | 16 ms | 0.13 GB |
| e5-base, int8 | 48.0 | 92.5 | 97.5 | 40 ms | 0.29 GB |

The larger model had to be at least 3 points better at R@10 to be worth its size. It is not better at all. The int8
file is twice as fast but loses 3.5 points at R@5.

### Images and documents in one list

These questions share many words with their answers. Everyday requests for one's own notes do not, so
`eval/mixed.py` adds 30 short notes with a request for each that mostly avoids its words («کادو برای مادرم چی بگیرم» for
«ایده‌های هدیهٔ تولد مامان: روسری ابریشمی…»), and puts everything in one library: 150 photos, 20 screenshots, 3,103 texts.
Found within the first 1 / 3 / 10 results:

| Requests for | Without meaning | With a strict threshold | **What the app does** |
|---|---|---|---|
| photos, "the photo that …" | 84 / 97 / 99 | 83 / 97 / 99 | 81 / 95 / 99 |
| photos, bare description | 83 / 96 / 99 | 82 / 95 / 99 | 50 / 87 / 99 |
| screenshots | 69 / 75 / 100 | 56 / 75 / 100 | 69 / 100 / 100 |
| 15 notes | 0 / 0 / 0 | 7 / 20 / 20 | 33 / 47 / 73 |
| 15 notes, "the note about …" | 0 / 0 / 0 | 20 / 20 / 27 | 53 / 60 / 87 |
| 15 held-out notes | 0 / 0 / 0 | 7 / 20 / 20 | 27 / 33 / 53 |
| 15 held-out notes, "the note about …" | 0 / 0 / 0 | 20 / 20 / 20 | 27 / 47 / 60 |
| articles (MIRACL) | 14 / 24 / 44 | 50 / 75 / 90 | 44 / 78 / 95 |

- The similarity of the best text says little about whether it is relevant: 0.85 is typical both for the right note and
  for the best of 3,000 texts that have nothing to do with a photo request. When in doubt, images and texts therefore
  alternate, and a bare description of a photo often comes second or third instead of first.
- Naming the kind of file ("the photo that", "the note about") settles it. It is a preference and hides nothing.
- 3,000 encyclopedia articles are far more distraction than most personal libraries have.

### Pages from a browser

A history holds thousands of pages that nobody meant to keep. `eval/mixed.py --pages` adds 2,487 titles and addresses of
Persian news pages to the same library, and 30 requests for them in other words («فایده‌های خوردن آب گرم» for «آب را به این ۱۲
دلیل داغ بنوشید»). Found within the first 1 / 3 / 10 results:

| Requests for | No pages | Pages among the texts | **Pages ranked apart, × 0.8** |
|---|---|---|---|
| photos, "the photo that …" | 81 / 95 / 99 | 81 / 95 / 99 | 81 / 95 / 99 |
| photos, bare description | 50 / 87 / 99 | 45 / 86 / 99 | 50 / 86 / 99 |
| screenshots | 69 / 100 / 100 | 62 / 94 / 94 | 69 / 100 / 100 |
| 15 notes | 33 / 47 / 73 | 20 / 27 / 53 | 27 / 47 / 67 |
| 15 notes, "the note about …" | 53 / 60 / 87 | 40 / 53 / 67 | 53 / 60 / 87 |
| 15 held-out notes | 27 / 33 / 53 | 27 / 27 / 47 | 27 / 33 / 53 |
| 15 held-out notes, "the note about …" | 27 / 47 / 60 | 27 / 47 / 53 | 27 / 47 / 60 |
| articles (MIRACL) | 44 / 78 / 95 | 44 / 77 / 94 | 44 / 78 / 94 |
| 30 pages | | 70 / 87 / 87 | 67 / 83 / 90 |
| 30 pages, "the site about …" | | 70 / 87 / 90 | 70 / 90 / 90 |

In one ranking with the files, pages push them down, and with enough pages even out of the candidates. Ranked apart they
cannot. The factor settles ties in favour of files; 1.0, 0.9 and 0.7 were also considered, and the same requests were used
to choose it. A real history also has logins, carts and search pages, which were not measured.

Titles are embedded at about 70 per second on 2 threads. With 20,000 pages, the first reading of the history takes 2 s,
each later one 0.3 s, and a search 80 ms plus the query vectors.

## Reading documents

`eval/pdf_text.py`, 24 pages of Persian PDFs made with three fonts in two sizes:

| | Words read correctly | Worst page |
|---|---|---|
| Text layer as PDFium gives it | 37.9% | 16.7% |
| **Text layer, lines rebuilt from the positions of the letters** | 97.4% | 81.4% |
| OCR of the page | 100% | 100% |
| OCR of an imitated scan (200 dpi, turned, blurred, noisy) | 100% | 100% |

PDFium returns many Persian words with their letters in reverse. On a PDF of Persian Wikipedia 60% of the words agreed
with OCR before and 96% after. Rebuilding takes about 10 ms per page and OCR about a second, so OCR is kept for pages
without text and for files whose text layer disagrees with what the page shows. What remains wrong is mostly missing or
extra spaces in one of the fonts.

## Understanding speech

`eval/speech.py`, 2 threads. The talks are 30-second clips from Persian YouTube videos, mostly everyday speech
([asr-farsi-youtube-chunked-30-seconds](https://huggingface.co/datasets/pourmand1376/asr-farsi-youtube-chunked-30-seconds),
Apache-2.0). FLEURS (CC BY 4.0) is read aloud. Only words that carry meaning are counted, and they must be spelled the
same:

| Model | Talks: words heard | Heard words that are right | FLEURS: words heard | Time per second of sound | Download |
|---|---|---|---|---|---|
| Whisper small | 34% | 38% | | 0.16 s | 0.49 GB |
| Omnilingual 300M CTC, int8 | 31% | 36% | 78% | 0.30 s | 0.37 GB |
| Whisper large-v3-turbo | 63% | 72% | 77% | 0.29 s | 1.6 GB |
| **Whisper large-v3-turbo Persian (givia v5), int8** | 73% | 85% | 93% (trained on it) | 0.29 to 0.46 s | 0.82 GB |

These are 20 clips of each set. The times were taken while other work was running, so they are upper bounds.

On 60 talks the chosen model hears 74% of the words. With the rules of the app's keyword search, which also match the
beginnings of words, 77% are found. The subtitles are part of the problem: many turn everyday speech into written
Persian («می‌خواهد» for «می‌خواد»). In four clips they do not belong to the sound at all: in three the speech is over early,
and one is an English lecture with Persian subtitles. Without those four, which were picked out by listening with two
models after seeing the scores, 82% of the words are found. The model may have been trained on some of these
YouTube channels; this could not be checked.

- Reading a bad window again with a beam of 5, without times, with a penalty for repetition or with random
  sampling did not help, so nothing is read twice.
- On silence, noise and synthetic music the chosen model writes nothing. The original model writes «موسیقی».
- The language is recognised every 30 seconds. The English lecture came out in English, but in clips of three to four
  seconds English and German were taken for Persian.

## Videos

A video is looked at once a second, and a frame is kept when it differs from the last one that was kept. `eval/scenes.py` makes twelve
videos, 18 minutes together, from 120 photos shown for 2 to 20 seconds with zooms and an unsteady hand:

| Frames | Per minute | Views with at least one frame |
|---|---|---|
| Every 2 seconds | 30.0 | 100% |
| Every 5 seconds | 12.2 | 89% |
| Every 10 seconds | 6.1 | 72% |
| **When 20 of 64 fingerprint bits or 15% of the colour change** | 8.4 | 100% |
| When 28 bits or 20% change | 6.9 | 98% |

### Finding the video and the moment

`eval/videos.py` adds 24 files, 32 minutes together, to the library of 170 images: the twelve videos above with 36 of the talks as
their sound, eight recordings with the other 24 talks, and four silent videos of the 16 screenshots. The questions about
talks were written from the subtitles, mostly in other words. Photos that are also in the library as files are left out.

| Requests for | R@1 | R@5 | R@10 | Right moment |
|---|---|---|---|---|
| a photo seen in a video (116), "the video of …" | 78% | 94% | 97% | 96% |
| the same, kind not said | 63% | 88% | 96% | 96% |
| a talk (30), "the video where they talk about …" | 87% | 93% | 97% | 100% |
| the same, kind not said | 90% | 93% | 97% | 100% |
| a screenshot shown in a video (14) | 100% | 100% | 100% | 100% |
| photos as before (150) | 82% | 99% | 99% | |
| screenshots as before (16) | 69% | 100% | 100% | |

"Right moment" counts the files that were found, and allows 10 seconds before or after. It was 71% for photos until a
stray word that was said could no longer outweigh the scene; that was changed after seeing these numbers. The
screenshots are now also in the videos, which compete with them: without the videos the result is still 81% / 100% / 100%.

Reading took 14 minutes, 0.45 seconds for each second of video or sound, with other work running beside it.

## Nearly identical images

`eval/duplicates.py`. Copies count as found when the fingerprint, the image model and the text all agree:

| Copy | 20 photos | 16 screenshots |
|---|---|---|
| Half size | 90% | 100% |
| JPEG, quality 40 | 90% | 100% |
| Smaller and compressed, as messengers do | 85% | 100% |
| 15% brighter | 95% | 75% |
| 2% cut off each side | 90% | 100% |
| 5% cut off each side | 80% | 62% |

Wrongly taken for copies: none of the 6.5 million pairs among 3,600 different photos, and none of 40 pairs of receipts
and chats from one app that differ only in the amounts or in one message. The fingerprint alone accepts 212 and 40 of
them. The thresholds were chosen on these same images. Comparing 30,000 images takes 2.3 s.

## Categories

The rules were fixed on 120 random photos of Crossmodal-3600, then 400 others were classified and every photo that got a
category was judged by eye: people 84 of 89 right, nature 56 of 59, food 29 of 29. All 16 synthetic chats were
recognised. How many photos were missed was not counted. The image model cannot tell a receipt from other forms, so
receipts are recognised by their words, which has only been tried on synthetic ones.

## Speed and memory

`eval/speed.py`, 2 threads, each step in a fresh process:

| Step | Median | 95th percentile | Memory |
|---|---|---|---|
| Image vector (q4) | 440 ms | 450 ms | 135 MB |
| OCR, photo | 202 ms | 391 ms | 192 MB |
| OCR, screenshot 900×420 | 438 ms | 494 ms | 264 MB |
| OCR, screenshot 1920×1080 | 1103 ms | 1157 ms | 574 MB |
| Query vector (q4f16) | 152 ms | 168 ms | 738 MB |
| Text vector, 600 characters (q4f16) | 76 ms | 83 ms | 578 MB |
| Search in 100,000 vectors | 14 ms | 38 ms | + 307 MB for the vectors |

A whole search in the 170-image index took between 90 and 120 ms (median). Loading the models for queries takes about 6 s, which the web app does at start.

A vector takes 3 KB, so 10,000 images need about 31 MB, plus their thumbnails.

## Limits

- The videos were made for the test: photos with a moving view, talks cut into pieces of 30
  seconds, clean sound. Films from phones, with wind and several people talking at once, have not been measured.
- 16 screenshot requests are few: one more or less changes a score by 6 points. The person who wrote them also knew
  the screenshots.
- The weights, thresholds and the centring share were chosen on this small library, which the pipeline and mixed-library
  tables also use. Only the held-out notes were not looked at while choosing. The
  3,600-photo table was not used to choose them.
- Nobody has yet measured a real personal library. That is the test that counts.
