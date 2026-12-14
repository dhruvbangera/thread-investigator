import json,re,collections
d=json.load(open('dataset.json'))
T={t['thread_id']:t for t in d['mail']['threads']}
def guess(t):
    ms=t['messages']; txt=' '.join(m['text'] for m in ms).lower(); last=' '.join(m['text'] for m in ms[-2:]).lower()
    first=ms[0]['sender']
    if re.search(r'unassigned|not been assigned|neither .* assigned|no one is assigned|nobody has|not been allocated|undecided|not established|no individual has been assigned|haven.t allocated|assignment remains open|not agreed who|haven.t agreed|unclear who|neither of you is assigned|nobody has been assigned|hasn.t been assigned|noone',txt): return 'unclear'
    # third party: someone not owner, not first sender, says I'll take/accept
    for m in ms[1:]:
        if m['role']=='counterparty' and m['sender']!=first and re.search(r"i.ll (take|own)|i accept|i would be happy to take|accepted",m['text'].lower()): return 'waiting_on_other'
        if m['role']=='counterparty' and m['sender']==first and re.search(r'^|',m['text']) and False: pass
    if any(m['role']=='own' and re.search(r'handing|transferring|hand the',m['text'].lower()) for m in ms): return 'waiting_on_other'
    if re.search(r'\bi owe you\b|\bi still owe you the\b.*(comparison|map)|remains with me|summary still with me|will wait for|waiting (for|on) your|i.m still waiting|i.ll wait for|have not yet sent it|nothing remains on my side|i will (compile|provide|deliver)|i.ll deliver',last+' '+ms[0]['text'].lower()) and not re.search(r'\byou still (owe|need)|i still (owe|need)',last): return 'waiting_on_other'
    if re.search(r'nothing (further|left|else|remains|more)|no further|no action|no reply|all done|nothing outstanding|withdraw|disregard|cancel the .* request|closed|no response|no follow-up|needs no further',last): return 'resolved'
    return 'action_required'
c=collections.Counter(); wrong=[]
for x in d['cases']:
    g=guess(T[x['thread_id']]); ok=g==x['state']; c[(x['scenario'],ok)]+=1
    if not ok: wrong.append((x['thread_id'],x['scenario'],g,x['state']))
print(sum(v for (s,o),v in c.items() if o),'/96'); print(wrong)
