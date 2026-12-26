import tkinter as tk,random
win=tk.Tk()
win.title("Warehouse inventory overview")
c=tk.Canvas(win,width=760,height=490,bg="#18243b",highlightthickness=0)
c.pack()
def page(name,data):
    c.delete("all")
    c.create_text(380,56,text=name,font=("Arial",24,"bold"),fill="white")
    if isinstance(data,str):
        c.create_text(380,205,text=data,font=("Arial",24),fill="#8ffed6")
        data={'Overview':items}
    for i,(title,sub) in enumerate(random.sample(list(data.items()),len(data))):
        y=325+i*70 if len(data)==1 else 110+i*88
        x=random.randint(100,230)
        tag='box'+str(i)
        c.create_rectangle(x,y,x+400,y+65,fill='#415985',outline='',tags=tag)
        c.create_text(x+200,y+32,text=title,font=('Arial',20,'bold'),fill='white',tags=tag)
        c.tag_bind(tag,'<Button-1>',lambda e,t=title,s=sub:page(t,s))
items={'North region':{'Tools':'Stock 49    Reserved 13','Lighting':'Stock 71    Reserved 19','Furniture':'Stock 92    Reserved 4'},'South region':{'Tools':'Stock 55    Reserved 8','Lighting':'Stock 62    Reserved 6','Furniture':'Stock 38    Reserved 9'},'East region':{'Tools':'Stock 87    Reserved 27','Lighting':'Stock 11    Reserved 5','Furniture':'Stock 32    Reserved 12'}}
page('Inventory',items)
win.mainloop()