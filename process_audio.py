#!/usr/bin/env python3
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import List
from urllib.request import urlopen

import boto3

SUPPORTED_INPUT_FORMATS = {
    ".mp3": "mp3",
    ".m4a": "mp4",
}


def get_required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def get_prefix() -> str:
    # Backward compatible with older DEPLOY_PREFIX name.
    prefix = os.getenv("ENV_PREFIX", os.getenv("DEPLOY_PREFIX", "")).strip("/")
    if not prefix:
        raise ValueError("Missing required environment variable: ENV_PREFIX")
    return prefix


def get_target_languages() -> List[str]:
    raw = os.getenv("TARGET_LANGUAGE_CODES", "es,fr")
    languages = [item.strip() for item in raw.split(",") if item.strip()]
    if not languages:
        raise ValueError(
            "TARGET_LANGUAGE_CODES is empty. Example valid value: es,fr"
        )
    return languages


def split_for_translate(text: str, limit: int = 4500) -> List[str]:
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    current: List[str] = []
    current_len = 0
    for token in text.split(" "):
        add_len = len(token) + (1 if current else 0)
        if current_len + add_len > limit:
            chunks.append(" ".join(current))
            current = [token]
            current_len = len(token)
        else:
            current.append(token)
            current_len += add_len

    if current:
        chunks.append(" ".join(current))
    return chunks


def get_voice_for_language(lang_code: str) -> str:
    voices = {
        "es": "Lucia",
        "fr": "Lea",
        "de": "Vicki",
        "it": "Bianca",
        "pt": "Camila",
        "ja": "Mizuki",
        "ko": "Seoyeon",
        "en": "Joanna",
    }
    return os.getenv("POLLY_VOICE_ID", voices.get(lang_code, "Joanna"))


def sanitize_job_name_part(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._-]", "-", value)
    return cleaned[:60] or "audio"


def get_media_format_for_file(input_file: Path) -> str:
    media_format = SUPPORTED_INPUT_FORMATS.get(input_file.suffix.lower())
    if not media_format:
        supported = ", ".join(sorted(SUPPORTED_INPUT_FORMATS.keys()))
        raise ValueError(
            f"Unsupported input file extension for {input_file.name}. Supported: {supported}"
        )
    return media_format


def start_transcribe_job_with_retry(
    transcribe,
    base_name: str,
    media_uri: str,
    media_format: str,
    language_code: str,
    max_attempts: int = 5,
) -> str:
    safe_base = sanitize_job_name_part(base_name)
    for attempt in range(1, max_attempts + 1):
        job_name = f"{safe_base}-{int(time.time())}-{uuid.uuid4().hex[:8]}"
        try:
            print(f"Starting transcription job (attempt {attempt}): {job_name}")
            transcribe.start_transcription_job(
                TranscriptionJobName=job_name,
                Media={"MediaFileUri": media_uri},
                MediaFormat=media_format,
                LanguageCode=language_code,
            )
            return job_name
        except transcribe.exceptions.ConflictException:
            print(f"Job name conflict, retrying with new name: {job_name}")
            time.sleep(1)

    raise RuntimeError("Unable to create a unique transcription job name after retries.")


def wait_for_transcribe(transcribe, job_name: str, timeout_seconds: int = 1800) -> str:
    start = time.time()
    while True:
        response = transcribe.get_transcription_job(TranscriptionJobName=job_name)
        job = response["TranscriptionJob"]
        status = job["TranscriptionJobStatus"]
        print(f"Transcribe status for {job_name}: {status}")

        if status == "COMPLETED":
            return job["Transcript"]["TranscriptFileUri"]
        if status == "FAILED":
            reason = job.get("FailureReason", "Unknown failure")
            raise RuntimeError(f"Transcription job failed: {reason}")
        if time.time() - start > timeout_seconds:
            raise TimeoutError("Timed out waiting for transcription job completion.")

        time.sleep(10)


def fetch_transcript_text(uri: str) -> str:
    with urlopen(uri) as response:
        data = json.loads(response.read().decode("utf-8"))
    transcripts = data.get("results", {}).get("transcripts", [])
    if not transcripts:
        raise RuntimeError("No transcript text found in Transcribe response.")
    return transcripts[0].get("transcript", "").strip()


def translate_text_chunks(translate, text: str, source_lang: str, target_lang: str) -> str:
    translated_parts: List[str] = []
    for chunk in split_for_translate(text):
        result = translate.translate_text(
            Text=chunk,
            SourceLanguageCode=source_lang,
            TargetLanguageCode=target_lang,
        )
        translated_parts.append(result["TranslatedText"])
    return " ".join(translated_parts).strip()


def process_single_file(
    input_file: Path,
    s3,
    transcribe,
    translate,
    polly,
    bucket: str,
    env_prefix: str,
    source_lang_transcribe: str,
    source_lang_translate: str,
    target_languages: List[str],
) -> None:
    stem = input_file.stem
    media_format = get_media_format_for_file(input_file)
    input_key = f"{env_prefix}/audio_inputs/{input_file.name}"
    transcript_key = f"{env_prefix}/transcripts/{stem}.txt"

    print(f"Uploading source audio: {input_file} -> s3://{bucket}/{input_key}")
    s3.upload_file(str(input_file), bucket, input_key)

    media_uri = f"s3://{bucket}/{input_key}"
    job_name = start_transcribe_job_with_retry(
        transcribe=transcribe,
        base_name=stem,
        media_uri=media_uri,
        media_format=media_format,
        language_code=source_lang_transcribe,
    )

    try:
        transcript_uri = wait_for_transcribe(transcribe, job_name)
        transcript_text = fetch_transcript_text(transcript_uri)
        if not transcript_text:
            print(f"Transcript is empty for {input_file.name}; skipping translations/audio.")
            return

        print(f"Uploading transcript: s3://{bucket}/{transcript_key}")
        s3.put_object(
            Bucket=bucket,
            Key=transcript_key,
            Body=transcript_text.encode("utf-8"),
            ContentType="text/plain; charset=utf-8",
        )

        for target_lang in target_languages:
            translation_key = f"{env_prefix}/translations/{stem}_{target_lang}.txt"
            audio_key = f"{env_prefix}/audio_outputs/{stem}_{target_lang}.mp3"

            translated_text = translate_text_chunks(
                translate=translate,
                text=transcript_text,
                source_lang=source_lang_translate,
                target_lang=target_lang,
            )

            print(f"Uploading translation ({target_lang}): s3://{bucket}/{translation_key}")
            s3.put_object(
                Bucket=bucket,
                Key=translation_key,
                Body=translated_text.encode("utf-8"),
                ContentType="text/plain; charset=utf-8",
            )

            voice_id = get_voice_for_language(target_lang)
            print(f"Synthesizing {target_lang} audio with Polly voice: {voice_id}")
            speech = polly.synthesize_speech(
                Text=translated_text,
                OutputFormat="mp3",
                VoiceId=voice_id,
            )
            audio_bytes = speech["AudioStream"].read()

            print(f"Uploading audio output ({target_lang}): s3://{bucket}/{audio_key}")
            s3.put_object(
                Bucket=bucket,
                Key=audio_key,
                Body=audio_bytes,
                ContentType="audio/mpeg",
            )
    finally:
        try:
            transcribe.delete_transcription_job(TranscriptionJobName=job_name)
            print(f"Deleted Transcribe job: {job_name}")
        except Exception as exc:
            print(f"Warning: could not delete Transcribe job {job_name}: {exc}")


def list_audio_files(input_dir: Path) -> List[Path]:
    if not input_dir.exists():
        print("No audio_inputs directory found; nothing to process.")
        return []

    all_files = sorted([p for p in input_dir.iterdir() if p.is_file()])
    audio_files = []
    for file in all_files:
        if file.suffix.lower() in SUPPORTED_INPUT_FORMATS:
            audio_files.append(file)
        else:
            print(f"Skipping unsupported file extension: {file.name}")

    if not audio_files:
        supported = ", ".join(sorted(SUPPORTED_INPUT_FORMATS.keys()))
        print(f"No supported audio files ({supported}) found in audio_inputs; nothing to process.")
    return audio_files


def main() -> int:
    try:
        bucket = get_required_env("S3_BUCKET")
        region = get_required_env("AWS_REGION")
        env_prefix = get_prefix()
        source_lang_transcribe = os.getenv("SOURCE_LANGUAGE_CODE", "en-US")
        source_lang_translate = os.getenv("SOURCE_TRANSLATE_LANGUAGE_CODE", "en")
        target_languages = get_target_languages()
    except ValueError as exc:
        print(f"Configuration error: {exc}")
        return 1

    files = list_audio_files(Path("audio_inputs"))
    if not files:
        return 0

    session = boto3.Session(region_name=region)
    s3 = session.client("s3")
    transcribe = session.client("transcribe")
    translate = session.client("translate")
    polly = session.client("polly")

    for file in files:
        try:
            process_single_file(
                input_file=file,
                s3=s3,
                transcribe=transcribe,
                translate=translate,
                polly=polly,
                bucket=bucket,
                env_prefix=env_prefix,
                source_lang_transcribe=source_lang_transcribe,
                source_lang_translate=source_lang_translate,
                target_languages=target_languages,
            )
        except Exception as exc:
            print(f"Error while processing {file.name}: {exc}")
            return 1

    print("Audio processing completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
