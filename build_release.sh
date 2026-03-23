#!/bin/bash

# Define release name and version
PROJECT_NAME="ai-blog-orchestrator"
VERSION="v1.0.0"
ZIP_NAME="${PROJECT_NAME}-${VERSION}.zip"

echo "🧹 Cleaning up old release zips..."
rm -f ${PROJECT_NAME}-*.zip

echo "📦 Building new release: $ZIP_NAME"

# Create the zip archive, explicitly excluding unnecessary/sensitive files
zip -r $ZIP_NAME . -x \
  ".git/*" \
  "venv/*" \
  "env/*" \
  ".env" \
  "output/*" \
  "logs/*" \
  "*.pyc" \
  "*__pycache__/*" \
  "*.db" \
  "*.sqlite3" \
  "*.db-journal" \
  "autoblog/credentials/*.json" \
  ".DS_Store"

echo "✅ Done! Your clean release archive is ready: $ZIP_NAME"
