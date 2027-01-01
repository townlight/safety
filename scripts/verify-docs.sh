#!/usr/bin/env bash
set -euo pipefail
for file in README.md README.txt USER-MANUAL.md USER-MANUAL.txt CHANGELOG.md docs/index.html AGENTS.md MILESTONE_0_7_DONE.md; do
  if [[ ! -f "$file" ]]; then
    echo "VERIFY-DOCS: FAILED missing $file"
    exit 1
  fi
  for pattern in CivicUtility civicutility CivicElections civicelections CivicCourt civiccourt "0.1.1.dev0" "~=0.2" "MIT License" "MIT license" "1.3.0.dev4" "Shipping v0.1.1" "Ships Today"; do
    if grep -Fq "$pattern" "$file"; then
      echo "VERIFY-DOCS: FAILED stale marker '$pattern' found in $file"
      exit 1
    fi
  done
done
for file in CONTRIBUTING.md LICENSE LICENSE-CODE LICENSE-DOCS SECURITY.md SUPPORT.md CODE_OF_CONDUCT.md AGENTS.md install-manifest.json docs/AGENT-API.md docs/llms.txt docs/architecture.md docs/architecture-civicsafety.svg docs/github-discussions-seed.md; do
  if [[ ! -s "$file" ]]; then
    echo "VERIFY-DOCS: FAILED missing $file"
    exit 1
  fi
done
grep -Fq "townlight-core==1.3.0.dev7" README.md || { echo "VERIFY-DOCS: FAILED README pin"; exit 1; }
grep -Fq "townlight-core==1.3.0.dev7" USER-MANUAL.md || { echo "VERIFY-DOCS: FAILED USER-MANUAL pin"; exit 1; }
echo "VERIFY-DOCS: PASSED"
