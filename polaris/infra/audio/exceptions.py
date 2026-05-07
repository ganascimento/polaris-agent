class AudioTranscriptionError(Exception):
    pass


class AudioFileNotFoundError(AudioTranscriptionError):
    pass


class AudioTranscriptionFailedError(AudioTranscriptionError):
    pass


class AudioBackendUnavailableError(AudioTranscriptionError):
    """The faster-whisper library is not installed (or fails to import).

    Distinct from `AudioTranscriptionFailedError`: this is an admin/setup issue,
    not a problem with the user's audio file. Reinstall deps via
    `pip install -e .[dev]` (or `pip install faster-whisper`).
    """
