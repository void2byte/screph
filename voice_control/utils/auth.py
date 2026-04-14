from typing import Dict, List, Tuple, Optional


def build_auth_headers(
    iam_token: Optional[str], api_key: Optional[str], folder_id: Optional[str] = None
) -> Tuple[Tuple[str, str], ...]:
    headers: List[Tuple[str, str]] = []
    if iam_token:
        headers.append(("authorization", f"Bearer {iam_token}"))
    elif api_key:
        headers.append(("authorization", f"Api-Key {api_key}"))
    if folder_id:
        headers.append(("x-folder-id", folder_id))
    return tuple(headers)
