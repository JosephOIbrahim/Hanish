<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/wordmark-dark.svg">
    <img src="assets/readme/wordmark.svg" alt="HANISH" width="301">
  </picture>
</p>

# A prediction scoreboard that can't be gamed.

Hanish writes a prediction down first, watches what happens, and keeps score.

<br>

<a href="#01-demo"><img src="assets/readme/watch-the-demo.svg" alt="Watch the demo" height="64"></a>

<sub>v0.2.2 · Needs Python 3.11 or newer. Nothing else to install.</sub>

> [!WARNING]
> **v0.2.2 has known problems.** Use [v0.2.1](https://github.com/JosephOIbrahim/Hanish/releases/tag/v0.2.1) until v0.2.3 is out. [What is wrong](https://github.com/JosephOIbrahim/Hanish/releases/tag/v0.2.2)

<br>

| Go to | When you want to |
|:---|:---|
| **[01 Demo](#01-demo)** | See three predictions play out |
| **[02 How it works](#02-how-it-works)** | Understand how scoring works |
| **[03 Honest gaps](#03-honest-gaps)** | Know when it says "I don't know" |
| **[04 Not proved yet](#04-not-proved-yet)** | See what it hasn't proved yet |
| **[05 Reference](#05-reference)** | Read the rules, the results and the changes |

<img src="assets/readme/section-1.svg" alt="Section 1 of 5" width="100%" height="80">

## 01 Demo

```bash
git clone https://github.com/JosephOIbrahim/Hanish.git
cd Hanish
python3 demo.py
```

On Windows, use `python` in place of `python3`.

<br>

| Scene | What you see |
|:---|:---|
| **1. A result arrives** | The prediction missed. A later retry passes, and the score doesn't change |
| **2. Nothing arrives** | Hanish says `UNRESOLVABLE`. It doesn't guess |
| **3. The program dies** | It restarts, reads its files and finishes the job |

<img src="assets/readme/section-2.svg" alt="Section 2 of 5" width="100%" height="80">

## 02 How it works

```mermaid
flowchart TD
    accTitle: How Hanish scores a prediction
    accDescr: You make a prediction. Hanish writes it down, collects results as they arrive, and matches the first valid one. You get a hit, a miss or an honest unknown.
    A["You make<br/>a prediction"] --> B["Written<br/>down"]
    B --> C["Results<br/>collected"]
    C --> D["First valid<br/>one wins"]
    D --> E["You see<br/>the score"]
    classDef default fill:#CFCFCF,stroke:#0A0A0A,stroke-width:1.5px,color:#0A0A0A
    classDef software fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A
    class B,C,D software
    linkStyle default stroke:#808080,stroke-width:2px
```

<sub>Orange is Hanish. Gray is you.</sub>

<br>

**The first valid result decides.** Retrying until it passes won't change the score.

**Records are never edited.** A correction is a new line, so the history stays whole.

**It never crashes your program.** Bad data is counted, not thrown.

**It runs when you ask.** Nothing sits in the background.

<img src="assets/readme/section-3.svg" alt="Section 3 of 5" width="100%" height="80">

## 03 Honest gaps

A missing result isn't a miss. Hanish calls it a miss only when both of these are true:

- The source said it was finished, and how many records it sent.
- The source had promised an answer.

Otherwise the result is `UNRESOLVABLE`.

<br>

**Three numbers show its health**

| Number | The question it answers |
|:---|:---|
| **Closure rate** | Did the bookkeeping finish? |
| **Scoreable rate** | Did we learn anything? |
| **Capture** | Did the evidence arrive whole? |

<img src="assets/readme/section-4.svg" alt="Section 4 of 5" width="100%" height="80">

## 04 Not proved yet

**There is no evidence yet that its predictions are any good.** The published calibration corpus therefore contains zero eligible samples.

An early prediction was labelled `BLIND`, but its author could affect the result. It is now [excluded on the record](experiments/calibration-exclusions.jsonl).

<br>

**What works today** is the record keeping. When a real run on GitHub Actions finishes cleanly, it leaves a checked receipt.

**What comes next** is predictions made by a model that can't see or move the target.

<img src="assets/readme/section-5.svg" alt="Section 5 of 5" width="100%" height="80">

## 05 Reference

| Page | What it holds |
|:---|:---|
| **[Full guide](docs/guide.md)** | The eight laws, the layers and the file format |
| **[In Synapse](docs/synapse-loop.md)** | How Synapse uses Hanish |
| **[Harness](HARNESS.md)** | The team and tests that harden it |
| **[Changelog](CHANGELOG.md)** | What changed in each version |

<br>

<details>
<summary><strong>Tests and the old name</strong></summary>

<br>

```bash
python3 -m pytest tests/ -q
```

The tests need `pytest`. All 274 should pass. For history, v0.1.2 baseline: 41 tests.

The component formerly called **Prospect** is now **Hanish**. Historical wave prompts retain the former name.

</details>

<br>

### License

**There is no license file, so default copyright applies.**
