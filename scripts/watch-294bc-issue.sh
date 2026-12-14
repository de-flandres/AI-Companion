#!/usr/bin/env bash
set -euo pipefail
gh issue view 390 --repo JeensLab/AI-Companion --json state,updatedAt,comments --jq '"\(.state) \(.updatedAt) \(.comments|length)"'
