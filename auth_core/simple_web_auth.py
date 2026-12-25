"""Simple web authentication for Screph

This module provides a simplified way to authenticate users
through a redirect to the Django web interface.
"""

import webbrowser
import urllib.parse
from typing import Optional, Dict, Any
import requests
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.environment import get_api_base_url


class SimpleWebAuth:
    """Simple web authentication through the Django site"""
    
    def __init__(self):
        self.base_url = get_api_base_url()
        self.token: Optional[str] = None
        self.user_info: Optional[Dict[str, Any]] = None
    
    def start_auth(self, callback_url: str = "screph://auth/callback", state: str = "") -> str:
        """Starts the authentication process

        Args:
            callback_url: URL to return to after authentication
            state: Additional state to pass along

        Returns:
            URL for authentication
        """
        auth_params = {
            'callback': callback_url,
            'state': state
        }
        
        auth_url = f"{self.base_url}/user/simple-auth/?{urllib.parse.urlencode(auth_params)}"
        return auth_url
    
    def open_auth_page(self, callback_url: str = "screph://auth/callback", state: str = "") -> bool:
        """Opens the authentication page in the browser

        Args:
            callback_url: URL to return to after authentication
            state: Additional state to pass along

        Returns:
            True if the browser was opened successfully
        """
        try:
            auth_url = self.start_auth(callback_url, state)
            webbrowser.open(auth_url)
            return True
        except Exception as e:
            print(f"Error while opening the browser: {e}")
            return False
    
    def handle_callback(self, callback_data: str) -> bool:
        """Processes data from the callback URL

        Args:
            callback_data: Data from the callback URL (for example, "token=abc123&state=xyz")

        Returns:
            True if authentication succeeded
        """
        try:
            # Parse the parameters from the callback
            params = urllib.parse.parse_qs(callback_data)
            
            if 'token' in params:
                self.token = params['token'][0]
                # Get the user information
                return self._fetch_user_info()
            else:
                print("Token not found in the callback data")
                return False
                
        except Exception as e:
            print(f"Error while processing the callback: {e}")
            return False
    
    def authenticate_direct(self, username: str, password: str) -> bool:
        """Direct authentication through the API

        Args:
            username: User name
            password: Password

        Returns:
            True if authentication succeeded
        """
        try:
            response = requests.post(
                f"{self.base_url}/user/api/simple-auth/",
                json={
                    'username': username,
                    'password': password
                },
                timeout=10
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get('success'):
                    self.token = data.get('token')
                    self.user_info = data.get('user')
                    return True
            
            print(f"Authentication error: {response.json().get('error', 'Unknown error')}")
            return False
            
        except requests.RequestException as e:
            print(f"Network error during authentication: {e}")
            return False
        except Exception as e:
            print(f"Unexpected error during authentication: {e}")
            return False
    
    def _fetch_user_info(self) -> bool:
        """Gets user information by token

        Returns:
            True if the information was received successfully
        """
        if not self.token:
            return False
            
        try:
            response = requests.get(
                f"{self.base_url}/api/user_management/profile/",
                headers={
                    'Authorization': f'Token {self.token}'
                },
                timeout=10
            )
            
            if response.status_code == 200:
                self.user_info = response.json()
                return True
            else:
                print(f"Error getting the profile: {response.status_code}")
                return False
                
        except requests.RequestException as e:
            print(f"Network error while getting the profile: {e}")
            return False
        except Exception as e:
            print(f"Unexpected error while getting the profile: {e}")
            return False
    
    def is_authenticated(self) -> bool:
        """Checks whether the user is authenticated

        Returns:
            True if the user is authenticated
        """
        return self.token is not None and self.user_info is not None
    
    def get_token(self) -> Optional[str]:
        """Returns the authentication token

        Returns:
            The token, or None if not authenticated
        """
        return self.token
    
    def get_user_info(self) -> Optional[Dict[str, Any]]:
        """Returns information about the user

        Returns:
            A dictionary with user information or None
        """
        return self.user_info
    
    def logout(self) -> None:
        """Logs out of the system"""
        self.token = None
        self.user_info = None
    
    def test_connection(self) -> bool:
        """Tests the connection to the server

        Returns:
            True if the server is available
        """
        try:
            response = requests.get(
                f"{self.base_url}/user/simple-auth/",
                timeout=5
            )
            return response.status_code == 200
        except Exception:
            return False


# Usage example
if __name__ == "__main__":
    auth = SimpleWebAuth()
    
    # Connection test
    if auth.test_connection():
        print("Server is available")
        
        # Open the authentication page
        if auth.open_auth_page():
            print("The authentication page is open in the browser")
            print("After signing in, copy the data from the callback URL")
            
            # Simulate receiving callback data
            # In a real application this will be handled automatically
            callback_data = input("Введите callback данные (token=...): ")
            
            if auth.handle_callback(callback_data):
                print(f"Authentication succeeded! User: {auth.get_user_info()}")
            else:
                print("Authentication error")
    else:
        print("Server is unavailable")