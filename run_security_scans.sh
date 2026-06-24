#!/usr/bin/env bash
#
# run_security_scans.sh — Run all required security scans for PCSR ticket D453201850
#
# Usage: cd /Users/ambatiap/Mydata/genai/nova-sonic-bidi-agent && bash run_security_scans.sh
#
# Prerequisites:
#   - npm (for npm audit)
#   - semgrep (brew install semgrep)
#   - trivy (brew install aquasecurity/trivy/trivy)
#   - pip install pip-audit (for Python dependency scanning)
#
set -e

REPORT_DIR="./security-reports"
mkdir -p "$REPORT_DIR"

echo "════════════════════════════════════════════════════════════"
echo "  PCSR Security Scans — D453201850"
echo "  nova-sonic-bidi-agent"
echo "════════════════════════════════════════════════════════════"
echo ""

# ─────────────────── 1. npm audit (JavaScript dependencies) ───────────────────
echo "━━━ [1/5] npm audit (JavaScript) ━━━"
if command -v npm &>/dev/null; then
  # Generate package-lock.json if it doesn't exist
  if [ ! -f package-lock.json ]; then
    echo "  → Generating package-lock.json..."
    npm install --package-lock-only 2>/dev/null || true
  fi
  npm audit --json > "$REPORT_DIR/npm-audit.json" 2>&1 || true
  npm audit > "$REPORT_DIR/npm-audit.txt" 2>&1 || true
  echo "  ✅ Saved: $REPORT_DIR/npm-audit.json"
  echo "  ✅ Saved: $REPORT_DIR/npm-audit.txt"
else
  echo "  ⚠️  npm not found. Install Node.js first."
fi
echo ""

# ─────────────────── 2. Semgrep (JavaScript/Python static analysis) ───────────
echo "━━━ [2/5] Semgrep (Static Analysis) ━━━"
if command -v semgrep &>/dev/null; then
  semgrep --config auto ./src --json -o "$REPORT_DIR/semgrep-results.json" 2>/dev/null || true
  semgrep --config auto ./src -o "$REPORT_DIR/semgrep-results.txt" 2>/dev/null || true
  echo "  ✅ Saved: $REPORT_DIR/semgrep-results.json"
  echo "  ✅ Saved: $REPORT_DIR/semgrep-results.txt"
else
  echo "  ⚠️  semgrep not found. Install: brew install semgrep"
  echo "     Or use Slingshot: https://gamma.slingshot.gss.aws.dev/"
fi
echo ""

# ─────────────────── 3. pip-audit (Python dependencies) ───────────────────────
echo "━━━ [3/5] pip-audit (Python) ━━━"
if command -v pip-audit &>/dev/null; then
  pip-audit -r <(grep -v '^\[' pyproject.toml | grep -E '^\s+"' | sed 's/.*"\(.*\)".*/\1/') > "$REPORT_DIR/pip-audit.txt" 2>&1 || true
  echo "  ✅ Saved: $REPORT_DIR/pip-audit.txt"
elif command -v uv &>/dev/null; then
  echo "  → Using uv to check dependencies..."
  uv pip compile pyproject.toml -o "$REPORT_DIR/requirements-resolved.txt" 2>/dev/null || true
  if command -v pip-audit &>/dev/null; then
    pip-audit -r "$REPORT_DIR/requirements-resolved.txt" > "$REPORT_DIR/pip-audit.txt" 2>&1 || true
  fi
  echo "  ✅ Saved: $REPORT_DIR/requirements-resolved.txt"
else
  echo "  ⚠️  pip-audit not found. Install: pip install pip-audit"
  echo "     Alternatively, use Holmes: https://portal.prod.holmes.aws.dev/"
fi
echo ""

# ─────────────────── 4. Trivy (Container scan) ────────────────────────────────
echo "━━━ [4/5] Trivy (Container) ━━━"
if command -v trivy &>/dev/null; then
  # Scan the Dockerfile for misconfigurations
  trivy config ./Dockerfile --format json -o "$REPORT_DIR/trivy-dockerfile.json" 2>/dev/null || true
  trivy config ./Dockerfile -o "$REPORT_DIR/trivy-dockerfile.txt" 2>/dev/null || true
  echo "  ✅ Saved: $REPORT_DIR/trivy-dockerfile.json"
  
  # If image exists locally, scan it too
  if finch image inspect voice-assistant-backend:latest &>/dev/null 2>&1; then
    trivy image voice-assistant-backend:latest --format json -o "$REPORT_DIR/trivy-image.json" 2>/dev/null || true
    trivy image voice-assistant-backend:latest -o "$REPORT_DIR/trivy-image.txt" 2>/dev/null || true
    echo "  ✅ Saved: $REPORT_DIR/trivy-image.json"
  else
    echo "  ℹ️  Container image not built locally. Scanning Dockerfile only."
    echo "     Build with: finch build --platform linux/arm64 -t voice-assistant-backend:latest ."
  fi
else
  echo "  ⚠️  trivy not found. Install: brew install aquasecurity/trivy/trivy"
fi
echo ""

# ─────────────────── 5. cdk_nag (CDK security) ───────────────────────────────
echo "━━━ [5/5] cdk_nag (CDK) ━━━"
echo "  ℹ️  cdk_nag must be added to your CDK stack code."
echo "  To enable, add the following to cdk/app.py:"
echo ""
echo "    from cdk_nag import AwsSolutionsChecks"
echo "    from aws_cdk import Aspects"
echo "    Aspects.of(app).add(AwsSolutionsChecks())"
echo ""
echo "  Then run:"
echo "    cd cdk && pip install cdk-nag && cdk synth 2>&1 | tee $REPORT_DIR/cdk-nag-results.txt"
echo ""

# ─────────────────── Summary ─────────────────────────────────────────────────
echo "════════════════════════════════════════════════════════════"
echo "  📁 All reports saved to: $REPORT_DIR/"
echo ""
ls -la "$REPORT_DIR/" 2>/dev/null
echo ""
echo "  📎 Attach these to SIM ticket: D453201850"
echo "  🔗 Also run scans on Slingshot: https://gamma.slingshot.gss.aws.dev/"
echo "════════════════════════════════════════════════════════════"
