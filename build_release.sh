#!/bin/bash

# Define release name and version
PROJECT_NAME="ai-blog-orchestrator"
VERSION="v1.0.0"
ZIP_NAME="${PROJECT_NAME}-${VERSION}.zip"

echo "🧹 Cleaning up old release zips..."
rm -f ${PROJECT_NAME}-*.zip

echo "📦 Building new release: $ZIP_NAME"

# Check if there are uncommitted changes
if ! git diff-index --quiet HEAD --; then
    echo "⚠️  WARNING: You have uncommitted changes. These won't be in the zip!"
    echo "    Run 'git commit -a' first to include them."
fi

# Use git archive to natively build a clean zip (respects .gitignore natively)
git archive --format=zip -o "$ZIP_NAME" HEAD

echo "✅ Done! Your clean release archive is ready: $ZIP_NAME"
