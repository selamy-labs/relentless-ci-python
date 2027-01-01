# Private repositories named in public text

The `Public references` job turns a pull request red when its title,
description, branch name or a commit message names a repository of our owners
that the public cannot see. It runs again when the title or description is
edited. The `commit-msg` hook checks a commit message before it leaves the
machine.

## How it decides

`quality/public_references.py` finds `owner/repository`,
`owner/repository#number` and `github.com/owner/repository` for the owners in
`OWNERS`, in any letter case. It asks GitHub for each repository without
signing in. An answer means public. Status 404 means private or not existing,
and the check is red. There is no list of private names, because a list would
publish them, and hashes of short names can be guessed.

The log names the place, such as `title` or `commit <id>`, and never the
repository. Without a usable answer the check tries three times within about
20 seconds of waiting and is then red with a text that says so.

## Repair a red check

Edit the title or description, or rewrite the commit message and push again.
GitHub keeps earlier versions of an edited description visible until that
revision is deleted from its edit history. A branch cannot be renamed inside an
open pull request without closing it, so open a new one.

## Pull requests from outside

The job uses the `pull_request` event with a read-only token and no secrets.
For a pull request from a fork it checks out the checker from the default
branch and reads the submitted commits as data, without files. The fork still
supplies the workflow file itself, as for every `pull_request` workflow, so
review changes under `.github/workflows` before approving a run.

## Install the local hook

```sh
prek install
```

Run it once more in an existing clone: the `commit-msg` type is new.

## Use it in another public repository

Copy `.github/workflows/public-references.yml` and change the checkout so that
it fetches this checker at a reviewed full commit id:

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
  with:
    repository: selamy-labs/relentless-ci-python
    ref: <full commit id>
    persist-credentials: false
```

The pull request's own code is then never checked out. Add the hook to
`.pre-commit-config.yaml`, with `commit-msg` in `default_install_hook_types`:

```yaml
- repo: https://github.com/selamy-labs/relentless-ci-python
  rev: <full commit id>
  hooks:
    - id: public-references
```

Requiring the job before a merge is a repository setting and is made
separately.

## Known gaps

- A bare name without its owner is not recognized, nor is a product or person.
- Names that are encoded, split over lines or shown in an image are missed.
- Comments, reviews, file contents and tags are not read.
- Owners outside `OWNERS` are not asked for.
- GitHub starts no `pull_request` run while a pull request has merge conflicts.
- The check runs after the text is posted. Only the hook acts earlier.

Some text is red although it names no repository: a team mention, a container
image without a repository of the same name, or a branch called
`owner/topic`. Write those without the owner.
