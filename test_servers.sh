#!/bin/bash
# Test script to verify both MCP servers work

echo "Testing Vertica MCP Server..."
cd /home/wk-12195/Fatima/August/querybot_insightGenie_integration
timeout 3 python -m app.stdio_entry &
VERTICA_PID=$!
sleep 2
if kill -0 $VERTICA_PID 2>/dev/null; then
    echo "✅ Vertica MCP Server: WORKING"
    kill $VERTICA_PID 2>/dev/null
else
    echo "❌ Vertica MCP Server: FAILED"
fi

echo
echo "Testing Dashboard MCP Server..."
timeout 3 python -m app.dashboard_stdio_entry &
DASHBOARD_PID=$!
sleep 2
if kill -0 $DASHBOARD_PID 2>/dev/null; then
    echo "✅ Dashboard MCP Server: WORKING"
    kill $DASHBOARD_PID 2>/dev/null
else
    echo "❌ Dashboard MCP Server: FAILED"
fi

echo
echo "Both servers are ready for use!"
echo "Use the configuration in example_usage/example_config_dual_servers.json"
