# Model server role (Ollama)

Runs Ollama in one container and downloads the models the environment names. The platform
uses it for advisory checks only: a local model compares the statements of related rules on
a merge request and lists the pairs that may contradict (`gitlab/policy/spec_review.py`).
Nothing a model says stops a merge request, and nothing is sent outside the environment.

```yaml
# topology.yml
nodes:
  vm01:
    applications: [..., ollama]
app_settings:
  ollama:
    listen_private: true        # pipeline jobs run in containers and reach it on the private network
    models: [qwen3.5:4b]        # no default: choose it for the machine (below)
    keep_loaded: 5m             # how long a model stays in memory after the last question
```

The image is pinned by version and digest in `applications/catalog.yml`. Models are kept in
a Docker volume, so a restart does not download them again. One model is in memory and one
question is answered at a time.

**It has no sign-in.** Anybody who can reach the port can ask it questions and can download
or delete models. Publish it on a private network only, and on a real environment allow the
port from the machines that run pipeline jobs and from nowhere else.

## Choosing the model for an environment

The model is a setting, so a machine with more memory and more processors should serve a
larger one. **Whoever rolls this out to an environment: do this before applying, and
recommend a model from what the machine has. Do not copy the lab's model without looking.**

1. Read what the machine has, with the applications that share it running:

   ```bash
   free -m | sed -n 2p; nproc; grep -o -w -E 'avx2|avx512f' /proc/cpuinfo | sort -u; nvidia-smi -L 2>/dev/null
   ```

   The memory that counts is the `available` column, not the total.

2. Pick the largest model that fits. A model needs its file size plus about 1 GB while it
   answers, and at least 2 GB should stay free for everything else.

   | Memory available | Processors | Model | File | What is known |
   |---|---|---|---|---|
   | under 6 GB | 4 | `qwen3.5:4b` | 3.4 GB | Measured on the lab, 22 December 2026: 20 of 22 pairs right, no contradiction missed, 2 false alarms, 23 s a pair |
   | 10 GB or more | 8 or more | `qwen3.5:9b` | 6.6 GB | Not measured here. Expect about half the speed of the 4B on the same processors |
   | 24 GB or more | 16 or more, or a GPU with 24 GB | `qwen3.5:27b` | 17 GB | Not measured here. On processors alone it is slow; worth it only with a GPU or for a review that may take minutes |

   `phi4-mini` (2.5 GB) was measured too: twice as fast as `qwen3.5:4b` but it missed 2 of
   11 contradictions, so it is not the default.

   This table was written on 22 December 2026. Models change every few months: look up what
   is current before choosing, and prefer one whose licence allows the use (the Qwen3.5
   models are Apache 2.0).

3. Measure the model on that machine before trusting it. The pairs have a known answer:

   ```bash
   MATRIX_MODEL_URL=http://127.0.0.1:11434 MATRIX_MODEL_NAME=<model> \
     python3 gitlab/policy/spec_review.py --pairs tests/spec_review_pairs.yaml
   ```

   Keep a model that misses no contradiction and answers a pair in under a minute. Between
   two that do, take the one with fewer false alarms. A larger model that is not better on
   these pairs is not worth its memory.

4. Put the model's name in `app_settings.ollama.models` (the server downloads it) and in the
   platform file (the pipeline asks for it by name). Changing the model later is the same
   two lines and one apply of each.

More than one name may be listed in `models`, to compare them on the machine. The role does
not delete a model that is no longer listed: `docker compose exec ollama ollama rm <model>`
in `/srv/alitech/services/ollama`.
