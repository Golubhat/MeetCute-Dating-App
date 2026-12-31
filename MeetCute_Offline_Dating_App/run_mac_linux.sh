#!/usr/bin/env sh

cd "$(dirname "$0")" || exit 1

# If internet connection isn't there, assign "127.0.0.1" to address
# If internet connection is there, assign the IPv4 Address to address
address="http://192.168.0.137:8000"

if command -v python3 >/dev/null 2>&1; then
    python3 server.py &
elif command -v python >/dev/null 2>&1; then
    python server.py &
else
    echo "Python is not installed!"
    exit 1
fi

sleep 2

# Open browser
if [ "$(uname)" = "Darwin" ]; then
    open "$address"
elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$address"
else
    echo "Open manually: $address"
fi

wait
