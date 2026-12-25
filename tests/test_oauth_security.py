#!/usr/bin/env python3
"""
Script for testing the security of the OAuth implementation
Checks PKCE, custom URI schemes and other security aspects
"""

import sys
import os
import hashlib
import base64
import secrets
import urllib.parse
import requests
from urllib.parse import urlparse, parse_qs

# Add the project path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from auth_core.secure_oauth_client import SecureOAuthClient
from auth_core.oauth_client import ModernOAuthClient


class OAuthSecurityTester:
    """
    Class for testing the security of the OAuth implementation
    """

    def __init__(self):
        self.server_url = "https://screph.com"
        self.client_id = "your_client_id_here"  # Replace with a real one
        self.custom_scheme = "screph"
        self.redirect_uri = f"{self.custom_scheme}://oauth/callback"

        # Test results
        self.test_results = []

    def log_test(self, test_name, passed, details=""):
        """
        Logs a test result
        """
        status = "✅ PASS" if passed else "❌ FAIL"
        result = {"test": test_name, "passed": passed, "details": details}
        self.test_results.append(result)
        print(f"{status} {test_name}")
        if details:
            print(f"    {details}")

    def test_pkce_generation(self):
        """
        Tests PKCE parameter generation
        """
        print("\n=== Testing PKCE generation ===")

        try:
            # Test SecureOAuthClient
            secure_client = SecureOAuthClient(
                client_id=self.client_id,
                server_url=self.server_url,
                custom_scheme=self.custom_scheme,
            )

            # Generate the PKCE parameters
            code_verifier, code_challenge = secure_client._generate_pkce_params()

            # Check the code_verifier length
            verifier_valid = 43 <= len(code_verifier) <= 128
            self.log_test(
                "PKCE Code Verifier Length",
                verifier_valid,
                f"Length: {len(code_verifier)} (должно быть 43-128)",
            )

            # Check the code_challenge format
            try:
                # Check that this is valid base64url
                decoded = base64.urlsafe_b64decode(code_challenge + "==")
                challenge_valid = len(decoded) == 32  # SHA256 = 32 bytes
                self.log_test(
                    "PKCE Code Challenge Format",
                    challenge_valid,
                    f"SHA256 hash length: {len(decoded)} bytes",
                )
            except Exception as e:
                self.log_test(
                    "PKCE Code Challenge Format", False, f"Invalid base64url: {e}"
                )

            # Check uniqueness
            code_verifier2, code_challenge2 = secure_client._generate_pkce_params()
            uniqueness_valid = code_verifier != code_verifier2
            self.log_test(
                "PKCE Parameters Uniqueness",
                uniqueness_valid,
                "Каждый вызов должен генерировать уникальные параметры",
            )

        except Exception as e:
            self.log_test("PKCE Generation", False, f"Exception: {e}")

    def test_state_generation(self):
        """
        Tests state parameter generation
        """
        print("\n=== Testing State generation ===")

        try:
            secure_client = SecureOAuthClient(
                client_id=self.client_id,
                server_url=self.server_url,
                custom_scheme=self.custom_scheme,
            )

            # Generate the state parameters
            state1 = secure_client._generate_state()
            state2 = secure_client._generate_state()

            # Check the length
            length_valid = len(state1) >= 32
            self.log_test(
                "State Parameter Length",
                length_valid,
                f"Length: {len(state1)} (должно быть >= 32)",
            )

            # Check uniqueness
            uniqueness_valid = state1 != state2
            self.log_test(
                "State Parameter Uniqueness",
                uniqueness_valid,
                "Каждый вызов должен генерировать уникальный state",
            )

        except Exception as e:
            self.log_test("State Generation", False, f"Exception: {e}")

    def test_authorization_url(self):
        """
        Tests authorization URL generation
        """
        print("\n=== Testing the Authorization URL ===")

        try:
            secure_client = SecureOAuthClient(
                client_id=self.client_id,
                server_url=self.server_url,
                custom_scheme=self.custom_scheme,
            )

            # Generate the authorization URL
            auth_url = secure_client.get_authorization_url()

            # Parse the URL
            parsed = urlparse(auth_url)
            params = parse_qs(parsed.query)

            # Check the required parameters
            required_params = [
                "response_type",
                "client_id",
                "redirect_uri",
                "code_challenge",
                "code_challenge_method",
                "state",
            ]

            for param in required_params:
                param_present = param in params
                self.log_test(
                    f"Authorization URL - {param}",
                    param_present,
                    f"Value: {params.get(param, ['MISSING'])[0][:50]}...",
                )

            # Check the values
            if "response_type" in params:
                response_type_valid = params["response_type"][0] == "code"
                self.log_test(
                    "Response Type Value",
                    response_type_valid,
                    f"Expected 'code', got '{params['response_type'][0]}'",
                )

            if "code_challenge_method" in params:
                challenge_method_valid = params["code_challenge_method"][0] == "S256"
                self.log_test(
                    "Code Challenge Method",
                    challenge_method_valid,
                    f"Expected 'S256', got '{params['code_challenge_method'][0]}'",
                )

            if "redirect_uri" in params:
                redirect_uri_valid = params["redirect_uri"][0] == self.redirect_uri
                self.log_test(
                    "Redirect URI",
                    redirect_uri_valid,
                    f"Expected '{self.redirect_uri}', got '{params['redirect_uri'][0]}'",
                )

        except Exception as e:
            self.log_test("Authorization URL Generation", False, f"Exception: {e}")

    def test_custom_uri_scheme(self):
        """
        Tests custom URI scheme support
        """
        print("\n=== Testing the Custom URI Scheme ===")

        try:
            secure_client = SecureOAuthClient(
                client_id=self.client_id,
                server_url=self.server_url,
                custom_scheme=self.custom_scheme,
            )

            # Check the redirect URI
            redirect_uri = secure_client.get_redirect_uri()

            # Check the scheme
            parsed = urlparse(redirect_uri)
            scheme_valid = parsed.scheme == self.custom_scheme
            self.log_test(
                "Custom URI Scheme",
                scheme_valid,
                f"Expected '{self.custom_scheme}', got '{parsed.scheme}'",
            )

            # Check the path
            path_valid = parsed.path == "/oauth/callback"
            self.log_test(
                "Custom URI Path",
                path_valid,
                f"Expected '/oauth/callback', got '{parsed.path}'",
            )

            # Check that there is no localhost
            no_localhost = (
                "localhost" not in redirect_uri and "127.0.0.1" not in redirect_uri
            )
            self.log_test(
                "No Localhost in Redirect URI",
                no_localhost,
                "Redirect URI не должен содержать localhost для безопасности",
            )

        except Exception as e:
            self.log_test("Custom URI Scheme", False, f"Exception: {e}")

    def test_callback_handling(self):
        """
        Tests callback URI handling
        """
        print("\n=== Testing Callback Handling ===")

        try:
            secure_client = SecureOAuthClient(
                client_id=self.client_id,
                server_url=self.server_url,
                custom_scheme=self.custom_scheme,
            )

            # Create a test callback URI
            test_code = "test_authorization_code"
            test_state = "test_state_value"
            callback_uri = f"{self.custom_scheme}://oauth/callback?code={test_code}&state={test_state}"

            # Test callback URI parsing
            try:
                parsed_data = secure_client._parse_callback_uri(callback_uri)

                # Check code extraction
                code_extracted = parsed_data.get("code") == test_code
                self.log_test(
                    "Authorization Code Extraction",
                    code_extracted,
                    f"Expected '{test_code}', got '{parsed_data.get('code')}'",
                )

                # Check state extraction
                state_extracted = parsed_data.get("state") == test_state
                self.log_test(
                    "State Parameter Extraction",
                    state_extracted,
                    f"Expected '{test_state}', got '{parsed_data.get('state')}'",
                )

            except Exception as e:
                self.log_test("Callback URI Parsing", False, f"Exception: {e}")

            # Test error handling
            error_callback = f"{self.custom_scheme}://oauth/callback?error=access_denied&error_description=User+denied+access"
            try:
                error_data = secure_client._parse_callback_uri(error_callback)
                error_handled = "error" in error_data
                self.log_test(
                    "Error Callback Handling",
                    error_handled,
                    f"Error: {error_data.get('error')}",
                )
            except Exception as e:
                self.log_test("Error Callback Handling", False, f"Exception: {e}")

        except Exception as e:
            self.log_test("Callback Handling", False, f"Exception: {e}")

    def test_security_cleanup(self):
        """
        Tests the cleanup of sensitive data
        """
        print("\n=== Testing Security Cleanup ===")

        try:
            secure_client = SecureOAuthClient(
                client_id=self.client_id,
                server_url=self.server_url,
                custom_scheme=self.custom_scheme,
            )

            # Generate the data
            auth_url = secure_client.get_authorization_url()

            # Check that the data is there
            data_present = hasattr(secure_client, "_code_verifier") and hasattr(
                secure_client, "_state"
            )

            # Clear the data
            secure_client.cleanup()

            # Check the cleanup
            data_cleared = (
                not hasattr(secure_client, "_code_verifier")
                or secure_client._code_verifier is None
            ) and (not hasattr(secure_client, "_state") or secure_client._state is None)

            self.log_test(
                "Sensitive Data Cleanup",
                data_cleared,
                "PKCE и state параметры должны быть очищены после использования",
            )

        except Exception as e:
            self.log_test("Security Cleanup", False, f"Exception: {e}")

    def run_all_tests(self):
        """
        Runs all security tests
        """
        print("🔒 OAuth Security Testing Suite")
        print("=" * 50)

        # Run all tests
        self.test_pkce_generation()
        self.test_state_generation()
        self.test_authorization_url()
        self.test_custom_uri_scheme()
        self.test_callback_handling()
        self.test_security_cleanup()

        # Sum up the results
        print("\n" + "=" * 50)
        print("📊 TEST RESULTS")
        print("=" * 50)

        passed_tests = sum(1 for result in self.test_results if result["passed"])
        total_tests = len(self.test_results)

        print(f"Tests passed: {passed_tests}/{total_tests}")
        print(f"Success rate: {(passed_tests/total_tests)*100:.1f}%")

        # Show the failed tests
        failed_tests = [result for result in self.test_results if not result["passed"]]
        if failed_tests:
            print("\n❌ FAILED TESTS:")
            for test in failed_tests:
                print(f"  - {test['test']}: {test['details']}")
        else:
            print("\n✅ ALL TESTS PASSED SUCCESSFULLY!")

        # Security recommendations
        print("\n🛡️ SECURITY RECOMMENDATIONS:")
        print("1. Always use PKCE for public clients")
        print("2. Generate unique state parameters for every request")
        print("3. Use custom URI schemes instead of localhost")
        print("4. Clear sensitive data after use")
        print("5. Verify the state parameter when receiving the callback")
        print("6. Use short token lifetimes")
        print("7. Rotate client credentials regularly")

        return passed_tests == total_tests


def main():
    """
    Main function
    """
    tester = OAuthSecurityTester()

    # Run the tests
    all_passed = tester.run_all_tests()

    # Return the exit code
    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
