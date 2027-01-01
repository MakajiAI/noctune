# noctune

[日本語](https://github.com/MakajiAI/noctune/blob/main/README.ja.md)

*Nocturne* + *tune*: it tunes while you sleep.

Finds faster settings for a local LLM engine while you sleep, and checks that the answers stay right.

It starts the engine with one set of settings, asks it the same 32 questions, measures tokens per second, stops it, and
tries the next set. At the end it measures the best candidate against your current settings again and says "faster",
"slower" or "no difference".

**Status: early (v0.1).** One engine is supported ([Strata](https://github.com/Niko1221/Strata)), and it was only run on
one PC. The screen messages and the reports are in Japanese for now.

## What it did on one PC

RTX 4070 Ti (12 GB), 64 GB DDR4, Windows 11, Qwen4-35B-A3B (GSQ-RCO IQ3_XXS) on Strata, engine 0.1.77, with a 9 GB GPU
memory budget. Nights 1 and 2 ran in a row on 2026-12-26 (1 h 38 min and 1 h 48 min of measuring). Night 3, on 2027-01-02,
started over from the original settings with the current version of the tuner (about 2 h 20 min):

| Night | Started from | Best candidate | Final check, tok/s | Right answers, all runs | Verdict |
|---|---|---|---|---|---|
| 1 | kv `int8`, reserve 960 MiB | kv `k8v4`, reserve 256 MiB | 116.1 → 129.4 (+11.4%) | 96/96 (baseline 192/192) | faster |
| 2 | the winner of night 1 | kv `q4_0`, reserve 256 MiB, prefill 2048 | 127.8 → 129.4 (+1.3%) | 96/96 (baseline 191/192) | no difference |
| 3 | the same settings as night 1 | Japanese output head off, reserve 256 MiB | 90.6 → 100.3 (+10.7%) | 127/128 (baseline 190/192) | faster |

Most of the gain came from the smaller GPU memory reserve, which lets the engine put more model parts on the GPU. That is
one PC, one model and three nights: expect other numbers on yours. Few desktop programs were open; with more of them, a
small reserve may turn out slower. During night 3 another program kept the CPU busy at the lowest priority, so compare its
numbers only with each other.

## Why not just try settings by hand

- **Speed alone misleads.** A setting that breaks the answers is thrown out.
- **The PC itself changes pace.** Once, the same settings went from 123 to 173 tok/s in the middle of a run. So the
  baseline is measured again every four trials, and each trial is compared with the baseline of its own time.
- **One fast run may be luck.** The winner is measured again in the order baseline, candidate, candidate, baseline.
  "Faster" needs every candidate run to beat every baseline run, by more than the baseline runs differ among themselves.
- **GPU memory is kept to a budget**, so all trials of a night have the same room.
- **Nights build on each other.** `night` starts from the last confirmed winner and hands on earlier results.

## Strata's own tuner, and similar tools

**Strata has a good tuner of its own** (`strata tune auto`). It measures candidates in turns with your settings, keeps only
gains above the noise, and takes about 20 minutes. Try it first. The difference, as read in the source of bundle 0.1.96:

| | Strata's tuner | noctune |
|---|---|---|
| Settings it picks by itself | only those that leave the answers identical | also some that may change the answers |
| How it protects the answers | leaves such settings out unless you allow them | asks 32 questions and compares with your settings |
| Number format of the conversation memory (`kv`) | never picked automatically | tried |
| Smaller GPU memory reserve | not among its candidates | tried |

They were measured against each other **once**, on 2027-01-02, from the same settings and with the same 9 GB budget:

| | Time | Result |
|---|---|---|
| `strata tune auto`, quick mode, small differences allowed | 13 min | kept the settings it started from |
| noctune (night 3 above) | about 2 h 20 min | found settings that were 10.7% faster |

Read this with care. In its normal quick mode Strata had nothing to try on this PC, so small differences were allowed to give
it two candidates. The PC was noisy (7.4% between identical runs), so Strata would only have accepted a gain of 14.7% or
more, and it said that a small gain could be hidden. The gain came mainly from the GPU memory reserve, which Strata's tuner
does not touch: the 960 MiB is a safety margin, and giving it up is a trade-off, not a free win.

Other projects do parts of this for other engines. From their readmes on 2026-12-26 (none of them was run here):

- [nri99/llama-autotune](https://github.com/nri99/llama-autotune): llama.cpp, at night while the PC is idle.
- [tonbistudio/llamacpp-autotune](https://github.com/tonbistudio/llamacpp-autotune): llama.cpp, an AI agent runs the loop, with
  a noise rule and a perplexity check.
- [oktay-du/llm-autotune-bot](https://github.com/oktay-du/llm-autotune-bot): llama.cpp, with short correctness probes.
- [modelsphere/llm-autotune](https://github.com/modelsphere/llm-autotune): vLLM and SGLang on servers, overnight.

## Who picks the next settings

- **Nobody (default):** random untried settings, with a fixed seed. No AI, no network.
- **An AI you already have:** any command that takes a prompt and prints JSON. An example for Gemini through Antigravity's
  `agy` is included. The AI only proposes. The tuner checks every proposal against the allowed range, and the AI sees
  settings and scores, never the questions. If it fails, the random picker takes over.

Whether an AI picks better than chance is **not settled yet**. The one comparison so far was spoiled by a change of pace.

If you use an AI command that can act on your PC by itself, call it with its tools switched off, as in the example.

## Try it without an engine

Needs Python 3.11 or newer.

```
pip install noctune
noctune init my-noctune
cd my-noctune
noctune run --config configs/example-fake.toml --out runs/demo
```

`init` writes the example configs, the questions and the files for the AI example into a new folder. The run uses a
built-in fake engine and takes a minute or two. Read `runs/demo/report.md` afterwards. If the `noctune` command is not found, write
`python -m noctune` instead.

## Use it with Strata

1. Install Strata and the model yourself, and start it once by hand. The tuner refuses to start anything that would
   download a model or an engine.
2. In the folder made by `noctune init`, copy `configs/example-strata.toml` (no AI) or `configs/example-strata-agy.toml`
   (AI) to `configs/my.toml`, and replace every `REPLACE-ME` in the copy.
3. Stop your own Strata. Strata's stop command stops every running Strata, so the tuner will not begin while one runs.
4. Start a night:

```
noctune night --config configs/my.toml --home runs/nights
```

Add `--when-idle` to wait until nothing has used the GPU for 10 minutes. The same command again starts the next night, or
goes on with one that was cut off.

| Command | What it does |
|---|---|
| `init` | writes the example files into a new folder |
| `run` | one night in a folder of its own |
| `night` | one night that builds on the earlier ones in `--home` |
| `report` | writes `report.md` again from the results |
| `answer` | answers a waiting run: `wait`, `continue` (smaller budget) or `quit` |
| `compare` | puts two runs side by side, such as AI and no AI |

The results are in `report.md`, and the command line of the best settings in `best.txt`. Your engine's own configuration is
never changed.

## Limits

- Tested on Windows 11 with one NVIDIA card only. Linux and other GPUs are untested; without `nvidia-smi` the GPU memory
  budget cannot be kept.
- The nights above ran on Strata's terminal bundle 0.1.72, control part 0.1.78 and engine 0.1.77. Newer ones were
  only started a few times for one or two questions each: bundle 0.1.96 with engines 0.1.77 and 0.1.94, and bundle and engine
  0.1.101 from Strata 0.2.49, the newest on 2027-01-02. The tuner needed no change. No full night was run on any of them.
- If another program takes GPU memory just while the engine starts, few or no model parts may fit on the GPU. The tuner then
  starts the engine again, up to three times, and does not measure the bad start. A program that takes GPU memory later, while
  the questions are answered, is only noticed when the baseline is measured again.
- Bundle 0.1.96 and later replace the model's standard `expert-profile-40x256.bin` with a newer one at the first start, so speeds from
  before and after that are not comparable. Set `STRATA_QWEN4_STRP_PROFILE=0` before starting to keep the old file.
- Strata's launch-time tuning (`--tune quick`) was not part of the nights above. You can add it as a competitor in the config.
- The 32 questions are Japanese sales-tax quotations. They catch broken settings, not every loss of quality.

## Tests

```
git clone https://github.com/MakajiAI/noctune
cd noctune
pip install -e .[test]
python -m pytest
```

They use the fake engine and need no GPU. Run one after another they can take more than ten minutes.

## Credits

- [Strata](https://github.com/Niko1221/Strata) by Niko1221 (MIT): the engine being tuned. This is an independent project, and
  no Strata code is included.
- [Qwen4-35B-A3B](https://huggingface.co/Qwen) by the Qwen team, in the
  [GSQ-RCO quantization](https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF) by ISTA-DASLab.
- The Japanese output head measured above comes from mattyatea's
  [Qwen4-35B-A3B-UD-IQ4_XS-JA-NoZhLeak-GGUF](https://huggingface.co/mattyatea/Qwen4-35B-A3B-UD-IQ4_XS-JA-NoZhLeak-GGUF).
- The questions and the way verdicts are read come from my earlier study,
  [quantized-judge-j](https://github.com/MakajiAI/quantized-judge-j) (MIT).
- The code was written with Claude Code (Anthropic).

## License

[MIT](https://github.com/MakajiAI/noctune/blob/main/LICENSE)

If you sell noctune or use it in a paid service, I would be glad to hear about it in a
[GitHub issue](https://github.com/MakajiAI/noctune/issues). This is a request, not a condition of the license.
