<!-- Drop this section into https://github.com/madaxx01/citemem README.md -->

## Flagship Showcase: MayaKeeps

Want to see **CiteMem** running in a full local-first consumer application?

**[MayaKeeps](https://github.com/madaxx01/mayakeeps)** is an open-source AI journaling companion, OpenAI Realtime voice partner, and illustrated keepsake scrapbook built directly on `citemem`:

<p align="center">
  <a href="https://github.com/madaxx01/mayakeeps">
    <img src="https://raw.githubusercontent.com/madaxx01/mayakeeps/main/docs/media/citemem-inspector.png" alt="MayaKeeps CiteMem Memory Inspector" width="85%" />
  </a>
</p>

What MayaKeeps demonstrates with CiteMem:
- **Verbatim quote-backed user facts** (`subject="friend"`, `origin="user"`, `kind="fact"`, `status="asserted"`) paired with **persona state** (`subject="maya"`, `origin="persona"`, `kind="hypothesis"`, `status="tentative"`).
- **Live Memory Inspector UI** exposing `Memory.history()`, explicit user `Memory.verify()` via a custom verification policy, and `Memory.revise()` refutations.
- **Automatic derived-artifact invalidation:** refuting or verifying any fact immediately marks `subject_profile` artifacts `STALE` in the UI until rebuilt via `Memory.summarize()`.
- **Zero-config lexical retrieval** out of the box (ChatGPT subscription only) with automatic upgrade to **OpenAI hybrid retrieval** (`text-embedding-3-small`) when `OPENAI_API_KEY` is configured.
