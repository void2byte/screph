#!/usr/bin/env python3
"""
A simple test server for checking that the API works
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
import json
import time


class ProfileRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health/":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            response = {
                "status": "healthy",
                "timestamp": int(time.time()),
                "database": "healthy",
                "response_time_ms": 1.5,
                "version": "1.0.0",
            }
            self.wfile.write(json.dumps(response).encode())
        elif self.path == "/api/v1/profile/":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            response = {
                "user": {"id": 1, "username": "testuser", "email": "test@example.com"},
                "active_packages": [
                    {
                        "id": 1,
                        "package": {"name": "Test Package"},
                        "minutes_remaining": 10,
                    }
                ],
                "total_minutes_remaining": 10,
                "total_units_remaining": 40,
            }
            self.wfile.write(json.dumps(response).encode())
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not Found")

    def log_message(self, format, *args):
        # Quiet mode
        pass


if __name__ == "__main__":
    server_address = ("127.0.0.1", 8000)
    httpd = HTTPServer(server_address, ProfileRequestHandler)
    print(f"Starting test server on {server_address[0]}:{server_address[1]}")
    print("Press Ctrl+C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped")
        httpd.shutdown()
