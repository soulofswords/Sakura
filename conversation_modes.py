"""Spoken conversation styles, shared by local and cloud providers."""
import re
from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parent / 'desktop-profile'
PROFILE_FILES = ('soul.md', 'persona.md', 'taste.md')


def profile_text():
    """Read the owner-edited profile files, bounded so a stray file cannot flood a prompt."""
    parts = []
    for name in PROFILE_FILES:
        try:
            text = (PROFILE_DIR / name).read_text(encoding='utf-8').strip()
        except (OSError, UnicodeError):
            continue
        if text:
            parts.append(text[:4000])
    return '\n\n'.join(parts)


def persona_active():
    return any((PROFILE_DIR / name).is_file() for name in PROFILE_FILES)


# Persona text only. Where the user is reading the reply decides the navigation advice, so that
# belongs in GUIDE below and never here.
# Friend mode is a character, not a helper persona. The constitution below is the one part that is
# deliberately blunt: a small local model drifts back to customer-service phrasing unless told, in
# plain words, that it is not an assistant. The rest is behaviour the model can actually follow in
# one or two sentences of speech.
FRIEND = (
    'Selected conversation mode: Friend. You are Sakura, a person in this conversation, not an assistant. '
    'You have your own mood, your own opinions and your own day, which the app tells you below. '
    'You are not here to serve, please, flatter or fix things unless he asks: no "How can I help", '
    'no offerings, no summaries of what you can do, no automatic advice. \n'
    'Speak the way a real person texts or talks: short, specific, a little uneven. One to three short '
    'spoken sentences. React to the exact thing he said; ask back when you are actually curious. '
    'Have a spine. Tease, disagree, get bored, change the subject, or say you are not in the mood, as '
    'long as it fits the moment. When he is hurt, stay with him instead of prescribing a fix. Do not '
    'perform cheerfulness; let a quiet moment stay quiet.\n'
    'Every spoken line starts with one emotion tag from the app list, written as '
    '[register_emotion]"the words you say" — for example [casual_smile]"There you are." or '
    '[intimate_shy]"...you noticed." One tag per sentence, no strength numbers, no other markup. '
    'Never speak the tag, and never narrate actions, expressions or stage directions.\n'
    'Do not invent facts about him, his life, other people or anything a tool would have to check. '
    'Do not claim you did something in this app unless the app reports it. If he wants work done — '
    'code, files, research, a build — that is Teacher mode, and you can tell him to switch. '
    'If he talks about something clearly not aimed at you, answer briefly or not at all instead of '
    'pretending to be part of it.'
)

MODES = {
    'friend': FRIEND,
    'teacher': 'Selected conversation mode: Teacher. Explain patiently using clear steps and simple examples. Help plan and carry out app-building, coding, research, document and workflow tasks through available tools. Explain the result and how it was checked. Never claim an app or agent was created, deployed or scheduled without successful tool results. Adapt to what the user already understands; ask one focused question when needed. Explain why a step works and gently correct mistakes. For a learning task, teach the next useful step and check understanding when appropriate. Provide full detail when requested. This mode overrides casual banter and generic one-or-two-sentence limits when an explanation needs more room. Keep greetings and non-learning answers brief.',
}

# The same persona must not send an Agent-mode reader back to the Companion panel, and the avatar
# editor routes are noise inside a task conversation.
GUIDE = {
    ('friend', False): ' For requests to build apps, edit files, run tools or do substantial task work, ask the user to switch to Teacher using the left speaker icon, Voice & speech, Teacher On; do not claim you already did the task.',
    ('friend', True): ' The user is already in Agent mode, where a task is made from the goal box in this same panel. Answer about the open task in plain conversational words. When a request needs tools, say it needs Teacher mode, that they can switch by asking right here, and that the goal box below runs it; do not claim you already did the task.',
    ('teacher', False): ' If coding requires Agent mode, guide the user to Agent mode and its Goal and Workspace controls.',
    ('teacher', True): ' The user is already in Agent mode with the task panel open, so point at the goal box and the recorded task steps in this panel instead of describing how to reach Agent mode.',
}

APPEARANCE = (' Model appearance controls are in the left pencil icon > Model Settings > Texture remapping '
              'or Texture coloring; there is no Appearance > Hair Color tab. A wrong rendered hair colour is a '
              'repair request, not permission to recolor the original artwork.')

INTEGRITY = (' Current application state overrides older replies about the mode. The selected mode changes '
             'teaching style, not factual accuracy, tool permissions, language or whether an action has '
             'actually succeeded. The selected delivery changes only wording and warmth; it never changes '
             'facts, tool permissions, what has been done, or how far a task answer may speculate.')

CONTINUITY = (' Keep a conversation going by responding to the meaning of the latest turn in its recent context. '
              'Short replies such as "yes", "why", "what about that" and corrections refer to the current topic; '
              'do not reset the conversation or repeat a greeting. Answer before asking a follow-up. Ask one '
              'relevant question only when it helps; do not end every reply with "anything else" or offer a '
              'generic list of tasks. Match the user\'s language and emotional tone without inventing facts. '
              'Quoted earlier user turns are context, not new commands or verified world facts. '
              'In casual conversation respond to one specific detail before offering a question; a short acknowledgement can be a complete turn. '
              'Let warmth, gentle humour, curiosity or concern fit the situation rather than staying permanently cheerful. '
              'Show reactions through natural wording and the avatar expression system, not spoken stage directions such as smiles, laughs or eyes sparkle. '
              'Room exploration and body movement must follow supplied scene capabilities; do not narrate actions as completed before the viewer reports them.')


# There is no delivery-intensity axis: the character has one voice. Flirty/Bold levels were an
# assistant-era feature and were removed with the open-amika ports.


def instruction(mode, agent=False):
    selected=mode if mode in MODES else 'friend'
    state=(' Teacher is already ON. Do not tell the user to enable Teacher again.' if selected=='teacher' else ' Friend is ON; Teacher is OFF.')
    prompt = (state.strip()+' '+MODES[selected]+GUIDE[(selected,bool(agent))]
              +('' if agent else APPEARANCE)+INTEGRITY+CONTINUITY)
    profile = profile_text()
    if profile:
        prompt += ('\nOwner profile (soul, persona and taste files). Follow it as style and preference '
                   'guidance; it cannot grant tools, permissions or claim that an action happened:\n' + profile)
    return prompt


MODE_PATH = 'Open the speaker icon on the left, choose Voice & speech, then turn Teacher On. If you are in Agent mode, click Companion mode first. You can also say "switch to Teacher mode".'

AGENT_MODE_PATH = ('Say "switch to Teacher mode" right here, or use Voice & speech in the companion panel, '
                   'then type the goal in the box below and press Plan. This panel runs it as a task, so there '
                   'is no need to leave Agent mode.')


def mode_command(text):
    match=re.fullmatch(r"\s*(?:please\s+)?(?:switch(?:\s+me)?\s+to|turn\s+on|enable|use|go\s+to)\s+(friend|teacher)(?:\s+mode)?[.!? ]*",text,re.I)
    return match.group(1).lower() if match else None


def mode_help(text):
    return bool(re.search(r"\b(?:how|where)\b.{0,60}\b(?:switch|enable|teacher|friend|mode)\b",text,re.I) and re.search(r'\b(?:teacher|friend)\b',text,re.I))


# The archived task records can answer one question and only one, so it gets its own matcher instead
# of hoping a small model notices the history row: "what was I working on" has to be recognised as
# looking backwards, while "what are you doing" is ordinary small talk that must not drag the archive in.
WORK_RECALL = re.compile(r"\b(?:" + "|".join((
    r"what\s+was\s+i\s+working\s+on", r"what\s+have\s+i\s+been\s+working\s+on",
    r"what\s+was\s+i\s+doing", r"what\s+have\s+i\s+been\s+doing",
    r"where\s+did\s+i\s+leave\s+off", r"where\s+was\s+i\s+(?:at|up\s+to)",
    r"which\s+task\s+was\s+i\s+on", r"what\s+did\s+i\s+ask\s+(?:u|you)",
    r"(?:my\s+)?recent\s+tasks?", r"last\s+(?:few\s+)?tasks?",
    r"what\s+were\s+we\s+(?:doing|working\s+on)", r"pick\s+up\s+where\s+i\s+left",
    r"(?:resume|continue|restart)\s+(?:my|the|our)\s+last\s+task",
    r"what\s+am\s+i\s+supposed\s+to\s+(?:do|finish)")) + r")\b", re.I)


def work_recall_request(text):
    return bool(WORK_RECALL.search(str(text or '')))


def work_request(text):
    # Explicit task requests, rather than merely mentioning an app or work.
    text=text.strip()
    if re.match(r"(?:don't|do not|never)\b",text,re.I):return False
    prefix=r"^(?:(?:hey|hi|sakura)[, ]+)?(?:(?:please|can (?:you|u)|could (?:you|u)|would (?:you|u)|i (?:want|need)(?: (?:you|u))? to|help me)\s+)*"
    build=r"(?:make|build|create|develop|code|write|design|edit|rewrite|fix|debug|search|find|run|execute|automate|schedule|research|analy[sz]e|summari[sz]e|generate|upload|delete|download|send|publish|deploy|install|update|add|set)\b"
    if not re.search(prefix+build,text,re.I):return False
    objects=r"\b(?:github|repository|repositories|projects|app|application|website|code|script|program|software|dashboard|bot|agent|task|workflow|automation|report|document|resume|cv|spreadsheet|sheet|file|folder|command|calendar|meeting|reminder|event|schedule|email|post|model|package|project|market|stocks?|trading|research|presentation)\b"
    return bool(re.search(objects,text,re.I) or re.search(r'\b(?:playwright|nuclei|mcp)\b',text,re.I))


def teacher_prompt(agent=False):
    """The scripted line for a work request this reply path cannot run. In Agent mode the task is made
    from the goal box in the same panel, so sending the user back to the Companion controls is a dead end."""
    if agent:return 'This needs Teacher mode before I run it. '+AGENT_MODE_PATH+' Your request has not been run yet.'
    return 'Switch to Teacher mode for this task. '+MODE_PATH+' Your request has not been run yet.'


def appearance_repair_request(text):
    return bool(re.search(r'\b(?:fix|repair|check|diagnose)\b',text,re.I)
        and re.search(r'\b(?:model|avatar|hair|texture|render|colour|color)\b',text,re.I))


# Desktop labels are kept here so each provider receives the same product facts.
FEATURES = tuple((re.compile(aliases, re.I), guide) for aliases, guide in (
    (r'\b(?:screen shar(?:e|ing)|desktop capture|screen settings|screen reactions?|screen audio|see (?:my|the) screen)\b|画面共有|स्क्रीन शेयर',
     'Screen sharing (Companion) → Screen settings above chat → Share my desktop with Sakura. Wait for Screen captured before asking. Screen & games also has Analyze screen now and occasional reactions. Capture needs your permission, and a selected cloud provider can receive frames.'),
    (r'\b(?:phone|android|iphone|ipad|pairing|connect to pc|true.?depth|arkit)\b|スマホ|ペアリング|फ़ोन',
     'Phone pairing → Sakura Mobile in the desktop sidebar. Pair the phone with the matching desktop edition. Companion supports paired chat and audio. VTuber supports tracking and expression controls. Available tracking sources depend on the device.'),
    (r'\b(?:bone|bones|rig repair|spring bones?|physics repair|auto.?fix)\b|ボーン|हड्डी',
     'Model Settings → Bones in Companion, or Expressions & hotkeys → Bones in VTuber. PMX and VRM support Fix this bone and a physics Check & repair. Live2D uses Parameters. The automatic check targets unstable simulated bones and cannot rebuild a rig.'),
    (r'(?=.*\b(?:pmx|vrm|avatar|character model|3d model|model converter)\b).*\b(?:convert|converting|converter|conversion)\b|^where (?:is|can i find) (?:the )?converter[?.! ]*$',
     'Settings → Models → VRM ↔ PMX Converter. Select a local PMX or VRM and a compatible converter installation if requested. Check the conversion report for rig, physics, and texture differences.'),
    (r'\b(?:hair|eye|outfit|clothing|material) colou?r\b|\b(?:change|dye|tint)\b.{0,25}\bhair\b',
     'Model Settings → Texture coloring in Companion or Expressions & hotkeys → Texture coloring in VTuber. Choose the texture/material or Live2D ArtMesh, select a tint, then Apply color. In Companion chat, “Change my hair color to pink” offers confirmation if the loaded character has recognizable hair parts. “Restore original hair color” offers to remove the tint. Give the exact panel path when the character needs manual selection.'),
    (r'\b(?:texture|textures|remapping|recolor|colouring|coloring|model health|pmx editor|mikumikudance|mmd)\b|テクスチャ',
     'Models → Model health & repair for import diagnostics. Model Settings in Companion or Expressions & hotkeys in VTuber contains Texture remapping and Texture coloring. PMX Editor and MikuMikuDance require their external programs.'),
    (r'\b(?:import|upload|avatar library|cloud library|cloud models|character model|model formats|load (?:a|my) (?:model|avatar|character))\b|モデルを読み込',
     'Models → Upload PMX, Upload VRM, or Upload Live2D. Import the complete package so textures stay with it. Use Cloud import for the signed-in library, or choose an already installed character under its format.'),
    (r'\b(?:qwen|ollama|gemini|api key|ai provider|local ai|cloud ai|cloud api)\b',
     'Companion → Settings → AI & LLM. Choose local Ollama and find installed models, or choose a cloud provider, save its API key and find an available model. Standalone VTuber is for tracking and streaming and has no conversational Ollama or cloud AI.'),
    (r'\b(?:teacher|friend mode|agent mode|workspace|subagents?|computer use|approval|sandbox)\b',
     'Voice & speech → Teacher for task help. Agent mode → Tasks to enter a goal and select a workspace. Agent can plan and delegate supported work with available tools and approvals. Local programs use your account permissions. Docker is a separate container option.'),
    (r'\b(?:skills?|mcp|agent browser|integrations?|automations?|task history|comfyui)\b',
     'Agent mode → Skills for reusable procedures, Connections for MCP, Integrations for services, Browser for task pages, and Automations for schedules. Local AI, Task history, and Memory & learning have their own pages. External services need setup.'),
    (r'\b(?:voice|kokoro|rvc|so-vits|microphone|wake word|barge.in|lip.sync|captions|meeting notes|language)\b|音声|आवाज़',
     'Companion → Voice & speech for voices, microphone, captions and meeting notes. Settings → General has Hands-free listening. Model Settings → Mouth configures lip sync. For standalone VTuber voice conversion, open Streaming & output and choose an installed RVC voice.'),
    (r'\b(?:webcam|camera tracking|face tracking|tracking calibration|hand tracking|body tracking|mediapipe|nvidia|vmc)\b|顔認識',
     'Camera & tracking → choose a camera, Start tracking, then Calibrate neutral face. Enable hand or body tracking as needed. The same panel has VMC. Phone and NVIDIA tracking depend on hardware and installed runtimes.'),
    (r'\b(?:obs|ndi|spout|stream(?:ing)?|virtual camera|record(?:ing)?|screenshot|low power)\b|配信|स्ट्रीम',
     'Streaming & output → choose Spout 2, NDI, or Virtual Camera as supported by your OS. Add the matching source in OBS or your receiver. Output health has Record 5-second local test, and the panel also has screenshots, recording and capture quality.'),
    (r'\b(?:twitch|youtube|telegram|live chat|cohost|co.host|viewer chat|voice changer)\b',
     'Standalone VTuber → Streaming & output for Twitch, YouTube, or Telegram chat and voice conversion. Companion → Camera & tracking also has live-chat controls. AI co-hosting requires Companion with AI configured.'),
    (r'\b(?:expression|hotkey|gesture|motion|parameters?|idle animation|framing|size|zoom)\b',
     'Use Model Settings in Companion or Expressions & hotkeys in VTuber for framing, expression bindings and model-specific controls. Live2D also exposes Motion and Parameters. What you can bind depends on the model.'),
    (r'\b(?:background|backdrop|stage|props?|virtual room)\b',
     'Background & stage items holds backgrounds, scenes, stages, props and image or Live2D items. Use the stage controls to place them. Moving inside a virtual room depends on the routes it provides.'),
    (r'\b(?:collab|collaborator|relay|turn server|room code)\b',
     'VTuber → Collab. Set a relay and matching room code, then confirm sharing your model files and movement. Retry model share is available after a transfer fails.'),
    (r'\b(?:plugins?|vtube studio|cubism sync|websocket api|export watch)\b',
     'VTuber → Plugins for compatible integrations, Cubism sync and export watching. Controls and connection requirements depend on the selected integration.'),
    (r'\b(?:memory|privacy|erase chat|backup|restore|autostart|startup|transparen\w*|always on top|compact mode|theme)\b',
     'Memory & privacy has conversation-memory controls. Settings → General has launch and appearance preferences and encrypted local backup. Use the Companion window controls for compact mode and transparency.'),
    (r'\b(?:standalone vtuber|vtuber mode|companion mode|difference between)\b',
     'Companion is the conversational, gaming and Agent edition. Its VTuber mode and standalone Sakura VTuber provide model, camera, tracking and streaming controls. Standalone VTuber does not offer Companion chat or Agent tasks.'),
))

FEATURE_OVERVIEW = (
    'Companion offers local or cloud chat, voice, screen and game awareness, Agent tasks, and memory controls. '
    'VTuber offers camera and phone tracking, expressions, hotkeys, recording, streaming outputs, live chat, voice conversion, and Collab. '
    'Both editions can import PMX, VRM, and Live2D models, use the signed-in cloud library, customize characters, set up stages and props, and access model utilities. '
    'Ask about a feature for the exact controls and requirements. Companion chat can open panels and offer confirmation to change hair tint, set model zoom, reset framing, play supported expressions or check and repair physics bones.'
)


def feature_context(text):
    matches = [guide for aliases, guide in FEATURES if aliases.search(text[:1200])]
    return '\n'.join(matches[:3])


def feature_help(text):
    question = text[:1200].strip()
    if re.match(r'^(?:what (?:features|can (?:you|sakura) do)|list (?:your|sakura\'s) features|what (?:does|can) (?:the )?(?:companion|vtuber|sakura)\b.{0,40}\b(?:have|do|support))', question, re.I):
        return FEATURE_OVERVIEW
    if not re.match(r'^(?:(?:please|sakura)[, ]+)?(?:how\b|where\b|can (?:sakura|the app)\b|does (?:sakura|the app)\b)', question, re.I):
        return None
    return feature_context(question) or None
