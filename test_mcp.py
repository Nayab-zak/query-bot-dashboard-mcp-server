#!/usr/bin/env python3
import sys
import json

def main():
    print("Test MCP server starting...", file=sys.stderr, flush=True)
    
    # Simple echo server to test MCP protocol
    while True:
        try:
            line = input()
            if not line:
                break
            
            print(f"Received: {line}", file=sys.stderr, flush=True)
            
            # Parse JSON-RPC
            try:
                msg = json.loads(line)
                if msg.get("method") == "initialize":
                    response = {
                        "jsonrpc": "2.0",
                        "id": msg.get("id"),
                        "result": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "serverInfo": {"name": "test-server", "version": "1.0.0"}
                        }
                    }
                    print(json.dumps(response), flush=True)
                elif msg.get("method") == "notifications/initialized":
                    # No response needed for notification
                    pass
                else:
                    # Echo back unknown methods
                    response = {
                        "jsonrpc": "2.0",
                        "id": msg.get("id"),
                        "error": {"code": -32601, "message": "Method not found"}
                    }
                    print(json.dumps(response), flush=True)
                    
            except json.JSONDecodeError as e:
                print(f"JSON decode error: {e}", file=sys.stderr, flush=True)
                
        except EOFError:
            break
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr, flush=True)
            break
    
    print("Test MCP server exiting", file=sys.stderr, flush=True)

if __name__ == "__main__":
    main()
