# App-only GitHub Preview gate

[Прямые обновления: накопительная совместимость и критические релизы](APP_DIRECT_UPDATES.md).

This gate is inert until an independently reviewed, authorized
`deploy/app-only/release-approved.json` is added or replaced on **main**.
Changing the runtime package version alone does not start publication.
It cannot be dispatched from a branch and does not create or release any OCI
image. Keep each app-only tag (for example, `app-v0.1.0-dev.2`) separate from
the matching full-OCI preview tag and from already published versions.

Before activating, review the exact green foundation check and inspect the
`tested-otkrytie-app-only` artifact. Approve only the verified app source tree.
Use an exact merged main ancestor whose tree equals that tested head. The
manifest has the following fields (never save dummy values at the activation
path):

- `schema` = 1, `approved` = true, `version` = package version and `tag` = matching app-only preview tag.
- `source_revision` = full merged main app commit; `audited_head` = full verified PR commit with the same tree.
- `workflow_run_id`, `workflow_attempt` = exact reviewed Actions run and attempt, as integers.
- `artifact_id` = tested app artifact ID and `artifact_sha256` = SHA-256 of its ZIP (bare digest).
- `files` = map from the exact wheel basename, source archive basename and `SHA256SUMS` to their bare SHA-256s. Verify against the downloaded app artifact before approval.

The read-only job verifies the exact same-repository successful PR run, the
explicit native app overlay/recreate/restore step and, after dev1, a successful
upgrade of an already installed application with isolated rollback. It checks
the app artifact identity and all three byte sequences from a fresh deterministic rebuild. The
publication job alone can write repository contents. It checks both existing
drafts/releases and the exact Git ref, then atomically creates a new tag on the
checked source commit. It uploads the three small files to a draft, downloads
that draft's assets to verify their hashes, and independently enumerates every
asset page to require exactly the three approved names, IDs, sizes and digests.
It then publishes a prerelease (not latest), verifies all three files with
anonymous HTTPS reads and enumerates the public release assets anonymously a
second time. Extra or changed files fail closed.

A failure after tag/draft creation is not automatically retried, overwritten
or cleaned up. Inspect the actual GitHub state and finish only the explicitly
approved operation. If only anonymous confirmation is pending, do not create
another tag: check the same already-published assets again anonymously.

Reference: official GitHub [release REST API](https://docs.github.com/en/rest/releases/releases)
and [release asset API](https://docs.github.com/en/rest/releases/assets). No PAT,
external storage, Docker images, deployment or changes to the full OCI gate.
