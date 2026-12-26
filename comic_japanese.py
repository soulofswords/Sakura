"""Optional local Japanese comic recognizer and translator. No downloads or network calls."""
import io
import os
import re
import threading
from pathlib import Path
import unicodedata


# Nonverbal kana should not be translated as character names or dialogue.
_SOUNDS = {
    'オンオン':'WHINE', 'ス':'SWISH', 'シャ':'SWISH', 'タタタタ':'TAP TAP TAP',
    'カサ':'RUSTLE', 'カサカサ':'RUSTLE', 'チャ':'CLICK', 'ポイ':'TOSS',
    'タタタ':'TAP TAP TAP', 'カタカタ':'CLATTER', 'パラパラ':'FLUTTER',
    'ドン':'BOOM', 'ドカン':'KABOOM', 'ドゴ':'THUD', 'バン':'BANG',
    'ガン':'CLANG', 'ガシャン':'CRASH', 'バキ':'CRACK', 'ガチャ':'CLICK',
    'ザワザワ':'MURMUR', 'ザワ':'RUSTLE', 'シン':'Silence…', 'ドキ':'THUMP',
    'ドキドキ':'BA-DUMP', 'ガタ':'CLATTER', 'パチ':'SNAP', 'ズキ':'THROB',
    'キキ':'SCREECH', 'キ':'SQUEAK', 'ゴゴゴ':'RUMBLE', 'ザ':'RUSH',
    'ドドド':'RUMBLE', 'ダダダ':'RAT-A-TAT', 'ヒュ':'WHOOSH', 'ブン':'WHIRR',
    'バタン':'SLAM', 'カチ':'CLICK', 'ギャ':'AAH', 'ピンポン':'DING-DONG',
}


def sound_effect(text):
    text=unicodedata.normalize('NFKC',text).replace('...','…')
    if not re.fullmatch(r'[ァ-ヿーぁ-んっ…!?\s〜~・]+',text):
        return ''
    if not re.search('[ァ-ヺー]',text) and not re.search('[っ!〜~]',text):
        return ''
    key=re.sub(r'[ーっッ…!?\s〜~・]','',text)
    if len(key)<2 and len(text)<3:return ''
    key=''.join(chr(ord(c)+96) if 'ぁ'<=c<='ゖ' else c for c in key)
    return _SOUNDS.get(re.sub(r'(.)\1{3,}',r'\1\1\1',key),'')

_lock = threading.Lock()
_instance = None


def get_reader():
    global _instance
    if not os.environ.get('LOCALAPPDATA'):
        return None
    root = Path(os.environ['LOCALAPPDATA']) / 'SakuraReader' / 'models'
    if not (root / 'ja/model.bin').is_file():
        return None
    with _lock:
        if _instance is None:
            _instance = JapaneseReader(root)
        return _instance


class JapaneseReader:
    def __init__(self, root):
        import onnxruntime as ort
        import ctranslate2 as ct
        import sentencepiece as sp
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.add_session_config_entry('session.intra_op.allow_spinning','0')
        def session(name):
            return ort.InferenceSession(str(root/'ocr'/name),options,providers=['CPUExecutionProvider'])
        self.encoder = session('encoder_model.onnx')
        self.decoder = session('decoder_model_merged.onnx')
        self.vocab = (root/'ocr/vocab.txt').read_text('utf8').splitlines()
        self.past = [v.name for v in self.decoder.get_inputs() if v.name.startswith('past_key_values')]
        self.out = [v.name for v in self.decoder.get_outputs()]
        self.tokenizer = sp.SentencePieceProcessor(model_file=str(root/'ja/spm.ja.nopretok.model'))
        self.translator = ct.Translator(str(root/'ja'),device='cpu',compute_type='int8',intra_threads=6)

    def recognize(self, raw):
        from PIL import Image
        import numpy as np
        with Image.open(io.BytesIO(raw)) as image:
            im = image.convert('L').resize((224,224),Image.Resampling.BILINEAR)
        gray = np.asarray(im,dtype=np.float32)/127.5 - 1
        hidden = self.encoder.run(None,{'pixel_values':np.tile(gray,(1,3,1,1))})[0]
        inputs = {'encoder_hidden_states':hidden,'input_ids':np.array([[2]],dtype=np.int64),
                  'use_cache_branch':np.array([False])}
        inputs.update({k:np.empty((1,12,0,64),np.float32) for k in self.past})
        pieces=[]
        confidence=[]
        for _ in range(96):
            result = dict(zip(self.out,self.decoder.run(None,inputs)))
            logits=result['logits'][0,-1]
            idx=int(np.argmax(logits))
            if idx==3:break
            # This checkpoint emits a leading CLS of its own. Advance its
            # attention state, but never pass the marker to the translator.
            if not (idx==2 and _==0):
                if idx<5 or idx>=len(self.vocab):return ''
                confidence.append(1/float(np.exp(logits-logits[idx]).sum()))
                pieces.append(self.vocab[idx])
            inputs['input_ids'][0,0]=idx
            inputs['use_cache_branch'][0]=True
            for k in self.past:
                values=result[k.replace('past_key_values','present')]
                if values.size:inputs[k]=values
        else:return ''
        text=''.join(pieces).replace('##','').replace(' ','')
        if not confidence or sum(confidence)/len(confidence)<.50 or re.search(r'(.{2,6})\1{3}',text):
            return ''
        return text if re.search(r'[ぁ-ヿ一-鿿]',text) else ''

    def translate(self, lines):
        lines=[unicodedata.normalize('NFKC',s).replace('...','…') for s in lines]
        # Standalone interjections lack sentence context. Keep them brief
        # enough for small balloons and preserve their original punctuation.
        def short(s):
            base = s.rstrip('!?。…〜~ー')
            marks = ''.join(c for c in s[len(base):] if c in '!?…')
            direct = {'こんにちは':'Hello', 'こんばんは':'Good evening',
                      'え':'Huh', 'ええっ':'What', 'あれ':'Huh',
                      'でさ':'So…', 'ねえ':'Hey', 'えっ':'Huh',
                      'うん':'Yeah', 'ううん':'No', 'あっ':'Ah'}
            return direct[base]+marks if base in direct else sound_effect(s)
        output=[short(s) for s in lines]
        indexes=[i for i,v in enumerate(output) if not v]
        if not indexes:return output
        tokens=[self.tokenizer.encode(lines[i],out_type=str) for i in indexes]
        results=self.translator.translate_batch(tokens,beam_size=2,max_decoding_length=82,
                                                repetition_penalty=1.08)
        for i,r in zip(indexes,results):
            output[i]=''.join(r.hypotheses[0]).replace('▁',' ').replace('<unk>','').strip()
        return output
