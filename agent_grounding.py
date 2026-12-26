"""Window-relative targeting adapted from MiG-NJU/MiniSkydive, Apache-2.0.
Source https://github.com/MiG-NJU/MiniSkydive/blob/0adca31b1c502c883ce69a73916991389e3f95c5/src/skydive_agent/actions/windows_executor.py
Changes: only coordinate mapping retained, frame type generalized, window validation added.
See MiniSkydive-LICENSE.txt.
"""
def map_windows_coords(
    x: int | float,
    y: int | float,
    *,
    frame: object | None,
    primary_bounds: tuple[int, int, int, int],
    coord_space: str = "pixel",
) -> tuple[int, int]:
    """Map model coordinates (`0..frame.width` or `0..1000`) to primary Windows display pixels."""
    ox, oy, pw, ph = primary_bounds
    pw, ph = max(1, pw), max(1, ph)
    if coord_space == "pixel" and frame is not None and frame.width > 0 and frame.height > 0:
        nx = max(0.0, min(1.0, float(x) / float(frame.width)))
        ny = max(0.0, min(1.0, float(y) / float(frame.height)))
    elif coord_space == "pixel":
        return (
            ox + max(0, min(pw - 1, int(round(float(x))))),
            oy + max(0, min(ph - 1, int(round(float(y))))),
        )
    else:
        nx = max(0.0, min(1.0, float(x) / 1000.0))
        ny = max(0.0, min(1.0, float(y) / 1000.0))
    return (
        ox + max(0, min(pw - 1, int(round(nx * (pw - 1))))),
        oy + max(0, min(ph - 1, int(round(ny * (ph - 1))))),
    )




def icon_target(model,row,frame,goal,history):
    """Allow a single, independently reviewed navigation icon on this exact frame."""
    from PIL import ImageDraw
    from agent_desktop_workflow import vision
    number={'type':'integer','minimum':0,'maximum':1000}
    kinds=['back','menu','expand navigation','BLOCKED']
    result=vision(model,row,dict(goal=goal,previous=history),
        'Only locate an unlabelled in-app navigation icon needed for the goal. Use 0..1000 normalized coordinates of its centre, origin top left. Never select a command, window chrome, permission or content. When uncertain choose BLOCKED.',
        {'kind':{'type':'string','enum':kinds},'x':number,'y':number},frame=frame)
    kind=result['kind']
    if kind not in kinds[:-1] or kind in history or any(type(result[k])!=int or not 0<=result[k]<=1000 for k in ('x','y')):
        return
    x,y=map_windows_coords(result['x'],result['y'],frame=None,primary_bounds=(0,0,*frame.size),coord_space='normalized')
    if not (12<=x<frame.width-12 and 44<=y<frame.height-12):return
    marked=frame.copy()
    ImageDraw.Draw(marked).ellipse((x-11,y-11,x+11,y+11),outline='#ff0080',width=2)
    verdict=vision(model,row,dict(goal=goal),
        'Identify the icon exactly centered in the pink ring. Only allow harmless navigation needed for the goal. Reject commands, text, title bar, content, permissions, ambiguity or empty space as BLOCKED.',
        {'kind':{'type':'string','enum':kinds}},frame=marked)
    if verdict['kind']==kind:return kind,(x-12,y-12,24,24)
