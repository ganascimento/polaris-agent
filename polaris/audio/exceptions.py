class AudioTranscriptionError(Exception):
    pass


class AudioFileNotFoundError(AudioTranscriptionError):
    pass


class AudioTranscriptionFailedError(AudioTranscriptionError):
    pass
