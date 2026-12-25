"""Modern HTTPS callback server for OAuth with improved security"""

import threading
import logging
import ssl
import os
import secrets
from html import escape
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from typing import Optional, Callable, Dict, Any
from screph_process.messages import translate

logger = logging.getLogger(__name__)


def create_self_signed_cert(cert_dir: Path, hostname: str = "localhost") -> tuple[str, str]:
    """Creates a self-signed certificate for HTTPS"""
    try:
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        import datetime
        import ipaddress
        
        # Create the directory for certificates
        cert_dir.mkdir(parents=True, exist_ok=True)
        
        cert_file = cert_dir / "cert.pem"
        key_file = cert_dir / "key.pem"
        
        # If the certificates already exist and have not expired, use them
        if cert_file.exists() and key_file.exists():
            try:
                # Check the certificate validity period
                with open(cert_file, "rb") as f:
                    cert_data = f.read()
                cert = x509.load_pem_x509_certificate(cert_data)
                
                # If the certificate is still valid for at least 30 days
                if cert.not_valid_after > datetime.datetime.utcnow() + datetime.timedelta(days=30):
                    logger.info(f"Using existing certificates: {cert_file}, {key_file}")
                    return str(cert_file), str(key_file)
            except Exception as e:
                logger.warning(f"Error checking the existing certificate: {e}")
        
        # Generate a new private key
        private_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )
        
        # Create the certificate
        subject = issuer = x509.Name([
            x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
            x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "Local"),
            x509.NameAttribute(NameOID.LOCALITY_NAME, "Local"),
    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Screph OAuth"),
            x509.NameAttribute(NameOID.COMMON_NAME, hostname),
        ])
        
        cert = x509.CertificateBuilder().subject_name(
            subject
        ).issuer_name(
            issuer
        ).public_key(
            private_key.public_key()
        ).serial_number(
            x509.random_serial_number()
        ).not_valid_before(
            datetime.datetime.utcnow()
        ).not_valid_after(
            datetime.datetime.utcnow() + datetime.timedelta(days=365)
        ).add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName(hostname),
                x509.DNSName("127.0.0.1"),
                x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
            ]),
            critical=False,
        ).sign(private_key, hashes.SHA256())
        
        # Save the certificate
        with open(cert_file, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        
        # Save the private key
        with open(key_file, "wb") as f:
            f.write(private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption()
            ))
        
        logger.info(f"Created a new self-signed certificate: {cert_file}, {key_file}")
        return str(cert_file), str(key_file)
        
    except ImportError:
        logger.error("The cryptography library was not found. Install it: pip install cryptography")
        raise
    except Exception as e:
        logger.error(f"Error creating a self-signed certificate: {e}")
        raise


class SecureAuthHandler(BaseHTTPRequestHandler):
    """Secure OAuth callback handler with additional checks"""
    
    def __init__(self, *args, callback_func: Optional[Callable] = None, 
                 allowed_paths: Optional[list] = None, **kwargs):
        self.callback_func = callback_func
        self.allowed_paths = allowed_paths or ["/auth/callback", "/oauth/callback"]
        super().__init__(*args, **kwargs)
    
    def log_message(self, format, *args):
        """Override logging to use our logger"""
        # BaseHTTPRequestHandler includes the request target (and OAuth secrets)
        # in its normal access log. Malformed requests may not have a path at all.
        # Parsed paths are logged separately in do_GET.
        logger.info("OAuth callback HTTP event")
    
    def do_GET(self):
        """Handling GET requests with improved security"""
        try:
            url = urlparse(self.path)
            logger.info("Callback request received: %s", url.path)
            
            # Check the allowed paths
            if url.path not in self.allowed_paths:
                logger.warning(f"Invalid callback path: {url.path}")
                self._send_error_response(404, "Not Found")
                return
            
            # Parse the parameters
            params = parse_qs(url.query)
            
            # Check for OAuth errors
            if 'error' in params:
                error = params['error'][0]
                error_description = params.get('error_description', [''])[0]
                logger.warning("OAuth callback returned an error")
                self._send_error_response(400, f"OAuth Error: {error}", error_description)
                return
            
            # Extract the data
            auth_data = {
                'code': params.get('code', [''])[0],
                'state': params.get('state', [''])[0],
                'token': params.get('token', [''])[0],  # For backward compatibility
                'username': params.get('username', [''])[0],
                'email': params.get('email', [''])[0],
                'remaining_minutes': params.get('remaining_minutes', ['0'])[0]
            }
            
            logger.info("Callback data: code_present=%s, state_present=%s",
                        bool(auth_data['code']), bool(auth_data['state']))
            
            # Call the callback function if it is set
            success = True
            if self.callback_func:
                try:
                    success = self.callback_func(auth_data)
                except Exception as e:
                    logger.error(f"Error in the callback function: {e}")
                    success = False
            
            # Send the response
            if success and (auth_data['code'] or auth_data['token']):
                self._send_success_response()
            else:
                self._send_error_response(400, "Authentication Failed", 
                                        translate(
                                            "AccountMessages",
                                            "Не удалось получить код авторизации или токен",
                                        ))
                
        except Exception as e:
            logger.error(f"Error handling the OAuth callback: {e}")
            self._send_error_response(500, "Internal Server Error", str(e))
    
    def _send_success_response(self):
        """Sending the success response"""
        message = translate(
            "AccountMessages",
            "\n        "
            "<!DOCTYPE html>\n        "
            "<html>\n        "
            "<head>\n            "
            "<title>Авторизация успешна</title>\n            "
            "<meta charset=\"utf-8\">\n            "
            "<style>\n                "
            "body { font-family: Arial, sans-serif; text-align: center; padding: 50px; "
            "}\n                "
            ".success { color: #28a745; }\n                "
            ".container { max-width: 500px; margin: 0 auto; }\n            "
            "</style>\n        "
            "</head>\n        "
            "<body>\n            "
            "<div class=\"container\">\n                "
            "<h2 class=\"success\">✅ Авторизация успешна!</h2>\n                "
            "<p>Вы можете закрыть это окно и вернуться в приложение.</p>\n                "
            "<script>\n                    "
            "setTimeout(() => {\n                        "
            "window.close();\n                    "
            "}, 3000);\n                "
            "</script>\n            "
            "</div>\n        "
            "</body>\n        "
            "</html>\n        ",
        )
        
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(message.encode("utf-8"))
    
    def _send_error_response(self, status_code: int, title: str, description: str = ""):
        """Sending the error response"""
        title = escape(title)
        description = escape(description)
        message = translate(
            "AccountMessages",
            "\n        "
            "<!DOCTYPE html>\n        "
            "<html>\n        "
            "<head>\n            "
            "<title>Ошибка авторизации</title>\n            "
            "<meta charset=\"utf-8\">\n            "
            "<style>\n                "
            "body {{ font-family: Arial, sans-serif; text-align: center; padding: 50px; "
            "}}\n                "
            ".error {{ color: #dc3545; }}\n                "
            ".container {{ max-width: 500px; margin: 0 auto; }}\n            "
            "</style>\n        "
            "</head>\n        "
            "<body>\n            "
            "<div class=\"container\">\n                "
            "<h2 class=\"error\">❌ {title}</h2>\n                "
            "<p>{description}</p>\n                "
            "<p>Попробуйте авторизоваться снова.</p>\n            "
            "</div>\n        "
            "</body>\n        "
            "</html>\n        ",
        ).format(title=title, description=description)
        
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(message.encode("utf-8"))


class ModernCallbackServer:
    """Modern callback server with improved security"""
    
    def __init__(self, 
                 host: str = "127.0.0.1", 
                 port: Optional[int] = None,
                 use_https: bool = True,
                 callback_func: Optional[Callable] = None,
                 allowed_paths: Optional[list] = None):
        """
        Callback server initialization

        Args:
            host: Host to bind the server to
            port: Port (selected automatically if None)
            use_https: Use HTTPS
            callback_func: Function for handling callback data
            allowed_paths: Allowed paths for the callback
        """
        self.host = host
        self.use_https = use_https
        self.callback_func = callback_func
        self.allowed_paths = allowed_paths or ["/auth/callback", "/oauth/callback"]
        
        # Automatic port selection
        if port is None:
            self.port = int(os.environ.get('OAUTH_CALLBACK_PORT', 
                                         '8443' if use_https else '8765'))
        else:
            self.port = port
            
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._cert_file: Optional[str] = None
        self._key_file: Optional[str] = None
        self._session_token: str = secrets.token_urlsafe(32)
        
        logger.info(f"Callback server initialized: {host}:{self.port} (HTTPS: {use_https})")
    
    def start(self) -> bool:
        """Starting the callback server"""
        if self._server is not None:
            logger.info("The callback server is already running")
            return True
        
        try:
            if self.use_https:
                return self._start_https_server()
            else:
                return self._start_http_server()
        except Exception as e:
            logger.error(f"Error starting the callback server: {e}")
            return False
    
    def _start_https_server(self) -> bool:
        """Starting the HTTPS server"""
        try:
            # Create the certificates
            cert_dir = Path.home() / ".screph" / "oauth_certs"
            self._cert_file, self._key_file = create_self_signed_cert(cert_dir)
            
            # Create the handler with the callback function
            def handler(*args, **kwargs):
                return SecureAuthHandler(*args, 
                                       callback_func=self.callback_func,
                                       allowed_paths=self.allowed_paths,
                                       **kwargs)
            
            # Create the HTTPS server
            self._server = HTTPServer((self.host, self.port), handler)
            
            # Configure SSL
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(self._cert_file, self._key_file)
            
            # Apply SSL
            self._server.socket = context.wrap_socket(self._server.socket, server_side=True)
            
            # Run in a separate thread
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            
            logger.info(f"HTTPS callback server started on {self.host}:{self.port}")
            return True
            
        except Exception as e:
            logger.error(f"Error starting the HTTPS server: {e}")
            self._cleanup_server()
            
            # Fallback to HTTP
            logger.info("Switching to the HTTP server...")
            self.use_https = False
            self.port = int(os.environ.get('OAUTH_CALLBACK_PORT_HTTP', '8765'))
            return self._start_http_server()
    
    def _start_http_server(self) -> bool:
        """Starting the HTTP server"""
        try:
            def handler(*args, **kwargs):
                return SecureAuthHandler(*args, 
                                       callback_func=self.callback_func,
                                       allowed_paths=self.allowed_paths,
                                       **kwargs)
            
            self._server = HTTPServer((self.host, self.port), handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            
            logger.info(f"HTTP callback server started on {self.host}:{self.port}")
            return True
            
        except Exception as e:
            logger.error(f"Error starting the HTTP server: {e}")
            self._cleanup_server()
            return False
    
    def stop(self):
        """Stopping the callback server"""
        if self._server is None:
            return
            
        try:
            logger.info("Stopping the callback server...")
            self._server.shutdown()
            self._server.server_close()
            
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=5)
                
            logger.info("Callback server stopped")
        except Exception as e:
            logger.error(f"Error stopping the server: {e}")
        finally:
            self._cleanup_server()
    
    def _cleanup_server(self):
        """Cleaning up server resources"""
        self._server = None
        self._thread = None
        self._cert_file = None
        self._key_file = None
    
    def is_running(self) -> bool:
        """Checking whether the server is running"""
        return (self._server is not None and 
                self._thread is not None and 
                self._thread.is_alive())
    
    def get_callback_url(self) -> str:
        """Getting the URL for the OAuth callback"""
        protocol = "https" if self.use_https else "http"
        return f"{protocol}://{self.host}:{self.port}/auth/callback"
    
    def get_server_info(self) -> Dict[str, Any]:
        """Getting server information"""
        return {
            "host": self.host,
            "port": self.port,
            "protocol": "https" if self.use_https else "http",
            "callback_url": self.get_callback_url(),
            "running": self.is_running(),
            "session_token": self._session_token
        }
