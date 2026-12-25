"""Explicit prepared voice profiles; playback never synthesizes speech."""
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def profile(locale, provider=None):
    if locale not in ('ru-RU','en-US','zh-CN'):
        raise ValueError('Unsupported film language')
    provider=provider or ('chatgpt' if locale=='zh-CN' else 'google')
    if provider=='chatgpt' and locale=='zh-CN':
        return dict(backend='chatgpt-read-aloud',voice='vale',root=ROOT/'narration/chatgpt/zh-CN')
    if provider=='google' and locale in ('ru-RU','en-US'):
        return dict(backend='google-vids',voice='Knox',root=ROOT/f'narration/google/{locale}')
    if provider=='draft' and locale=='ru-RU':
        return dict(backend='vosk-tts',voice=4,root=ROOT/'narration/story')
    if locale == 'en-US':
        raise ValueError('English film uses its prepared Google narration')
    raise ValueError('The selected voice profile is unavailable for this language')

def verify_clip(clip, locale, backend, voice):
    p=clip.get('provenance',{})
    if backend=='vosk-tts':
        valid=clip.get('source')==backend and type(clip.get('speaker_id')) is int and clip['speaker_id']==voice
    elif backend=='google-vids':
        valid=p.get('backend')==backend and p.get('voice')==voice and p.get('language')==locale and bool(p.get('run_id'))
    else:
        valid=(backend=='chatgpt-read-aloud' and locale=='zh-CN' and clip.get('locale')==locale
               and p.get('backend')==backend and p.get('voice')==voice
               and bool(p.get('messageId')) and bool(p.get('sourceAacSha256')))
    if not valid:
        raise ValueError('Prepared film speech provenance mismatch')
