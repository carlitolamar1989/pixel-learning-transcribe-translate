# Multilingual Audio Pipeline (Pixel Learning Co.)

This project uses GitHub Actions and AWS services to turn source audio files (`.mp3` or `.m4a`) into:
- transcripts
- translated text
- translated speech audio

It is designed for accessibility and localization workflows, so one audio input can quickly become multi-language learning content.

## Architecture Flow

1. Add `.mp3` or `.m4a` files to `audio_inputs/`.
2. GitHub Actions runs `process_audio.py`.
3. Script uploads source audio to S3 under `{ENV_PREFIX}/audio_inputs/`.
4. Amazon Transcribe generates transcript text.
5. Amazon Translate translates transcript into target languages (default: `es,fr`).
6. Amazon Polly creates spoken audio for each translation.
7. Script uploads outputs to S3:
   - `{ENV_PREFIX}/transcripts/{filename}.txt`
   - `{ENV_PREFIX}/translations/{filename}_{lang}.txt`
   - `{ENV_PREFIX}/audio_outputs/{filename}_{lang}.mp3`

## Repository Files

- `process_audio.py`: Main AWS processing script (beginner-friendly, with logging and error handling).
- `requirements.txt`: Python dependencies (`boto3`).
- `.github/workflows/on_pull_request.yml`: Runs on PR to `main`, uses `ENV_PREFIX=beta`.
- `.github/workflows/on_merge.yml`: Runs on push to `main`, uses `ENV_PREFIX=prod`.
- `audio_inputs/`: Put source `.mp3` or `.m4a` files here.

## AWS Setup

1. Create an S3 bucket (or reuse an existing one).
2. Ensure the IAM principal used by GitHub Actions has permissions for:
   - S3 (`ListBucket`, `GetBucketLocation`, `GetObject`, `PutObject`, `DeleteObject`)
   - Transcribe (`StartTranscriptionJob`, `GetTranscriptionJob`, `ListTranscriptionJobs`, `DeleteTranscriptionJob`)
   - Translate (`TranslateText`)
   - Polly (`SynthesizeSpeech`, `DescribeVoices`)
3. Add or confirm bucket policy access for your IAM principal.

## GitHub Secrets

In GitHub: `Settings -> Secrets and variables -> Actions`, add:

- `AWS_ACCESS_KEY_ID`
- `AWS_SECRET_ACCESS_KEY`
- `AWS_REGION`
- `S3_BUCKET`

Important:
- Never hardcode secrets in code or workflows.
- This project reads all runtime configuration from environment variables.

## Workflow Triggers

### Pull Request workflow (`beta`)

- File: `.github/workflows/on_pull_request.yml`
- Trigger: PR targeting `main`
- Prefix used: `beta`

### Merge workflow (`prod`)

- File: `.github/workflows/on_merge.yml`
- Trigger: push to `main`
- Prefix used: `prod`

## How To Run Through GitHub Actions

1. Add one or more `.mp3` or `.m4a` files to `audio_inputs/`.
2. Create a branch, commit, and push.
3. Open a pull request to `main`:
   - PR workflow runs and uploads to `beta/...`
4. Merge the PR:
   - Merge workflow runs and uploads to `prod/...`

## Example S3 Output Paths

For `lesson1.mp3` and languages `es,fr`:

- `s3://<S3_BUCKET>/beta/audio_inputs/lesson1.mp3`
- `s3://<S3_BUCKET>/beta/transcripts/lesson1.txt`
- `s3://<S3_BUCKET>/beta/translations/lesson1_es.txt`
- `s3://<S3_BUCKET>/beta/translations/lesson1_fr.txt`
- `s3://<S3_BUCKET>/beta/audio_outputs/lesson1_es.mp3`
- `s3://<S3_BUCKET>/beta/audio_outputs/lesson1_fr.mp3`
- same pattern under `prod/...` after merge

## Environment Variables Used By `process_audio.py`

- Required:
  - `S3_BUCKET`
  - `AWS_REGION`
  - `ENV_PREFIX` (workflow sets `beta` or `prod`)
- Optional:
  - `TARGET_LANGUAGE_CODES` (default: `es,fr`)
  - `SOURCE_LANGUAGE_CODE` (default: `en-US`)
  - `SOURCE_TRANSLATE_LANGUAGE_CODE` (default: `en`)
  - `POLLY_VOICE_ID` (optional override voice)

## Troubleshooting

- `Configuration error: Missing required environment variable ...`
  - Confirm all required GitHub secrets exist and are spelled exactly.

- Transcribe access errors (`AccessDeniedException`, job start failures)
  - Verify IAM permissions include required Transcribe actions.
  - Confirm bucket policy allows your IAM principal.

- No outputs generated
  - Check if `audio_inputs/` is empty.
  - Script exits gracefully when there are no supported files (`.mp3`, `.m4a`).

- Unsupported files in `audio_inputs/`
  - Script logs and skips files that are not `.mp3` or `.m4a`.

- Translation or Polly errors
  - Confirm the region supports Translate and Polly voices for your target languages.

## Security Notes (Least-Risk Setup)

- Secrets are pulled from GitHub Actions secrets, not committed in repo.
- Workflows use fixed branch triggers (`PR -> main`, `push -> main`) and do not expose secrets in logs.
- Keep IAM permissions scoped to only the required bucket and AWS actions.
- Prefer using an IAM role via OIDC in the future to avoid long-lived access keys.
