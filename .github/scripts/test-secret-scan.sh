#!/usr/bin/env bash
# Exercise the quality-locked scanner through the actual Prek hooks.
set -euo pipefail

root=$(git rev-parse --show-toplevel)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
synthetic="ghp_$(printf '%s' 'a3K1b5Q2C6d8E0f4G9h7i2J5k1L3m6N8p0R4')"

fixture() {
  local repo
  repo=$(mktemp -d "$scratch/repo.XXXXXX")
  cd "$repo"
  git init --quiet
  git config user.name Fixture
  git config user.email fixture@example.org
  mkdir -p .github/scripts quality
  cp "$root"/{mise.toml,mise.lock,.pre-commit-config.yaml} .
  cp "$root/.github/scripts/secret-scan.sh" .github/scripts/
  cp "$root"/quality/gitleaks.{toml,ignore} quality/
  git add .
  git commit --quiet -m 'Approved policy'
}

rejects() {
  local diagnostic=$1 output
  shift
  if output=$(prek run "$@" 2>&1); then
    printf '%s\n' 'Expected the secret-scan hook to fail.' >&2
    return 1
  fi
  if [[ $output != *"$diagnostic"* || $output == *"$synthetic"* ]]; then
    printf '%s\n' 'Secret-scan diagnostic was missing or exposed the synthetic input.' >&2
    return 1
  fi
}

(
  fixture
  printf '%s\n' "$synthetic" > fixture.txt
  git add fixture.txt

  rejects 'Gitleaks rejected the Git scan' gitleaks --stage pre-commit
)

(
  fixture
  printf '%s\n' "$synthetic" > local.txt

  prek run gitleaks-tree --stage manual --all-files
)

for hook in gitleaks gitleaks-tree; do
  (
    fixture
    printf '%s\n' "$synthetic" > .gitleaksignore
    stage=manual
    if [[ $hook == gitleaks ]]; then
      stage=pre-commit
    fi

    rejects 'does not allow .gitleaksignore' "$hook" --stage "$stage" --all-files
  )
done

for change in missing added; do
  (
    fixture
    if [[ $change == missing ]]; then
      rm quality/gitleaks.ignore
    else
      printf '%s\n' 'fixture.txt:github-pat:1' > quality/gitleaks.ignore
    fi

    rejects 'canonical Gitleaks ignore file must exist and be empty' gitleaks-tree --stage manual --all-files
  )
done

(
  fixture
  BASE_SHA=$(git rev-parse HEAD)
  export BASE_SHA
  printf '%s\n' "$synthetic" > fixture.txt
  git add fixture.txt
  git commit --quiet -m 'Add synthetic fixture'
  git rm --quiet fixture.txt
  git commit --quiet -m 'Remove synthetic fixture'

  rejects 'Gitleaks rejected the Git scan' gitleaks-history --stage manual --all-files
)
