#!/bin/bash
# Starts Screph in development mode
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$PROJECT_ROOT"

# Output colours
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Prints coloured text
print_colored() {
    local color=$1
    local message=$2
    echo -e "${color}${message}${NC}"
}

# Check the virtual environment
if [ ! -d ".venv" ]; then
    print_colored $RED "❌ Virtual environment not found!"
    print_colored $YELLOW "💡 Run: powershell.exe -File scripts/setup_project.ps1"
    exit 1
fi

# Use the environment of this checkout even if another one is active in the shell.
source .venv/Scripts/activate

print_colored $GREEN "🚀 Starting Screph in DEVELOPMENT mode..."
print_colored $BLUE "🐍 Python: $("$VIRTUAL_ENV/Scripts/python.exe" --version 2>&1)"
print_colored $BLUE "📁 Virtual environment: $VIRTUAL_ENV"
echo

exec "$VIRTUAL_ENV/Scripts/python.exe" main.py --mode dev --verbose "$@"

