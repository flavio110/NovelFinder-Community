from __future__ import annotations

from pathlib import Path
from typing import Any
import base64
import ctypes
from ctypes import wintypes
import json


VERSION = "1.0-j3f5e20n-r4-r1"

GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
)


class DATA_BLOB(ctypes.Structure):

    _fields_ = [
        (
            "cbData",
            wintypes.DWORD,
        ),
        (
            "pbData",
            ctypes.POINTER(
                ctypes.c_byte
            ),
        ),
    ]


def _blob(
    raw: bytes,
):

    buffer = ctypes.create_string_buffer(
        raw,
        len(raw),
    )

    blob = DATA_BLOB(
        len(raw),
        ctypes.cast(
            buffer,
            ctypes.POINTER(
                ctypes.c_byte
            ),
        ),
    )

    return blob, buffer


def dpapi_encrypt(
    raw: bytes,
) -> bytes:

    if not raw:

        return b""


    source, source_buffer = _blob(
        raw
    )

    output = DATA_BLOB()


    result = (
        ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(
                source
            ),
            "NovelFinder Gmail Verification",
            None,
            None,
            None,
            0,
            ctypes.byref(
                output
            ),
        )
    )


    if not result:

        raise ctypes.WinError()


    try:

        return ctypes.string_at(
            output.pbData,
            output.cbData,
        )

    finally:

        ctypes.windll.kernel32.LocalFree(
            output.pbData
        )


def dpapi_decrypt(
    encrypted: bytes,
) -> bytes:

    if not encrypted:

        return b""


    source, source_buffer = _blob(
        encrypted
    )

    output = DATA_BLOB()


    result = (
        ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(
                source
            ),
            None,
            None,
            None,
            None,
            0,
            ctypes.byref(
                output
            ),
        )
    )


    if not result:

        raise ctypes.WinError()


    try:

        return ctypes.string_at(
            output.pbData,
            output.cbData,
        )

    finally:

        ctypes.windll.kernel32.LocalFree(
            output.pbData
        )


class GmailVerificationMailbox:

    def __init__(
        self,
        root: Path | str,
    ):

        self.root = Path(
            root
        )

        self.data_dir = (
            self.root
            / "data"
            / "free_resource_hunter"
        )

        self.token_path = (
            self.data_dir
            / "gmail_verification_token.dpapi"
        )

        self.data_dir.mkdir(
            parents=True,
            exist_ok=True,
        )


    def save_credentials(
        self,
        credentials,
    ) -> None:

        raw = credentials.to_json().encode(
            "utf-8"
        )

        protected = dpapi_encrypt(
            raw
        )

        from novelfinder.services.safe_io import atomic_write_bytes

        atomic_write_bytes(
            self.token_path,
            protected,
        )


    def clear_credentials(
        self,
    ) -> None:

        try:

            self.token_path.unlink(
                missing_ok=True
            )

        except Exception:

            pass


    def load_credentials(
        self,
    ):

        if not self.token_path.is_file():

            return None


        from google.oauth2.credentials import (
            Credentials,
        )


        try:

            protected = (
                self.token_path.read_bytes()
            )

            raw = dpapi_decrypt(
                protected
            )

            payload = json.loads(
                raw.decode(
                    "utf-8"
                )
            )


            credentials = (
                Credentials.from_authorized_user_info(
                    payload,
                    scopes=list(
                        GMAIL_SCOPES
                    ),
                )
            )

        except Exception:

            return None


        if (
            credentials
            and credentials.expired
            and credentials.refresh_token
        ):

            from google.auth.transport.requests import (
                Request,
            )

            credentials.refresh(
                Request()
            )

            self.save_credentials(
                credentials
            )


        return credentials


    def authorize(
        self,
        client_secret_path: Path | str,
    ):

        from google_auth_oauthlib.flow import (
            InstalledAppFlow,
        )


        flow = (
            InstalledAppFlow.from_client_secrets_file(
                str(
                    client_secret_path
                ),
                scopes=list(
                    GMAIL_SCOPES
                ),
            )
        )


        credentials = flow.run_local_server(
            host="localhost",
            port=0,
            open_browser=True,
            authorization_prompt_message=(
                "Autorize o NovelFinder no navegador."
            ),
            success_message=(
                "NovelFinder autorizado. "
                "Pode fechar esta janela."
            ),
            prompt="consent select_account",
            access_type="offline",
        )


        self.save_credentials(
            credentials
        )

        return credentials


    def service(
        self,
        credentials=None,
    ):

        if credentials is None:

            credentials = (
                self.load_credentials()
            )


        if credentials is None:

            raise RuntimeError(
                "GMAIL_NOT_AUTHORIZED"
            )


        from googleapiclient.discovery import (
            build,
        )


        return build(
            "gmail",
            "v1",
            credentials=credentials,
            cache_discovery=False,
        )


    def profile(
        self,
        credentials=None,
    ) -> dict[str, Any]:

        service = self.service(
            credentials
        )


        payload = (
            service.users()
            .getProfile(
                userId="me"
            )
            .execute()
        )


        address = str(
            payload.get(
                "emailAddress"
            )
            or ""
        ).strip()


        return {
            "address":
                address,

            "messages_total":
                int(
                    payload.get(
                        "messagesTotal"
                    )
                    or 0
                ),

            "threads_total":
                int(
                    payload.get(
                        "threadsTotal"
                    )
                    or 0
                ),
        }


    def _decode_part(
        self,
        value: str,
    ) -> str:

        if not value:

            return ""


        try:

            padded = (
                value
                + "="
                * (
                    -len(value)
                    % 4
                )
            )

            return base64.urlsafe_b64decode(
                padded.encode(
                    "ascii"
                )
            ).decode(
                "utf-8",
                errors="replace",
            )

        except Exception:

            return ""


    def _body_text(
        self,
        payload: dict[str, Any],
    ) -> str:

        collected = []


        def walk(
            part: dict[str, Any],
        ):

            mime = str(
                part.get(
                    "mimeType"
                )
                or ""
            ).casefold()

            body = (
                part.get(
                    "body"
                )
                or {}
            )

            data = str(
                body.get(
                    "data"
                )
                or ""
            )


            if (
                data
                and mime
                in {
                    "text/plain",
                    "text/html",
                }
            ):

                collected.append(
                    self._decode_part(
                        data
                    )
                )


            for child in (
                part.get(
                    "parts"
                )
                or []
            ):

                if isinstance(
                    child,
                    dict,
                ):

                    walk(
                        child
                    )


        walk(
            payload
            or {}
        )


        return "\n".join(
            collected
        )


    def recent_messages(
        self,
        *,
        query: str,
        maximum: int = 20,
    ) -> list[dict[str, Any]]:

        service = self.service()


        response = (
            service.users()
            .messages()
            .list(
                userId="me",
                q=str(
                    query
                ),
                maxResults=max(
                    1,
                    min(
                        50,
                        int(
                            maximum
                        ),
                    ),
                ),
            )
            .execute()
        )


        result = []


        for item in (
            response.get(
                "messages"
            )
            or []
        ):

            message_id = str(
                item.get(
                    "id"
                )
                or ""
            )


            if not message_id:

                continue


            message = (
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=message_id,
                    format="full",
                )
                .execute()
            )


            payload = (
                message.get(
                    "payload"
                )
                or {}
            )

            headers = {}


            for header in (
                payload.get(
                    "headers"
                )
                or []
            ):

                name = str(
                    header.get(
                        "name"
                    )
                    or ""
                ).casefold()

                value = str(
                    header.get(
                        "value"
                    )
                    or ""
                )


                if name:

                    headers[
                        name
                    ] = value


            result.append(
                {
                    "id":
                        message_id,

                    "thread_id":
                        str(
                            message.get(
                                "threadId"
                            )
                            or ""
                        ),

                    "from":
                        headers.get(
                            "from",
                            "",
                        ),

                    "to":
                        headers.get(
                            "to",
                            "",
                        ),

                    "subject":
                        headers.get(
                            "subject",
                            "",
                        ),

                    "date":
                        headers.get(
                            "date",
                            "",
                        ),

                    "internal_date":
                        str(
                            message.get(
                                "internalDate"
                            )
                            or ""
                        ),

                    "body":
                        self._body_text(
                            payload
                        ),
                }
            )


        return result


__all__ = [
    "GMAIL_SCOPES",
    "GmailVerificationMailbox",
]
