"""Browse the NFS inventory before extracting selected files or the full index."""
import contextlib
from datetime import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
from tkinter.scrolledtext import ScrolledText
from uuid import uuid4

from core import VERSION,application_dir,build_plan,extract,verify
from inventory import Inventory


def size_label(size):
    return f'{size/1024/1024:.1f} MiB' if size>=1024*1024 else f'{size/1024:.1f} KiB'


def launch():
    root=tk.Tk()
    root.title(f'NFS 目录浏览与提取 {VERSION}')
    root.geometry('1080x780')
    root.minsize(900,680)
    frame=ttk.Frame(root,padding=14)
    frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='NFS 目录浏览与提取',font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w')
    ttk.Label(frame,text='每次从当前客户端的清单、程序和包内资源引用恢复原始路径，再选择文件或目录提取。').pack(anchor='w',pady=(4,12))
    source=tk.StringVar()
    output=tk.StringVar()
    grid=ttk.Frame(frame)
    grid.pack(fill='x')
    grid.columnconfigure(1,weight=1)
    controls=[]
    manual_names = []
    for row,(label,variable) in enumerate([('客户端目录或 packageindex',source),('新的提取结果目录',output)]):
        ttk.Label(grid,text=label).grid(row=row,column=0,sticky='w',padx=(0,8),pady=4)
        entry=ttk.Entry(grid,textvariable=variable)
        entry.grid(row=row,column=1,sticky='ew',pady=4)
        def browse(var=variable):
            path=filedialog.askdirectory(title='选择保存位置' if var is output else '选择客户端目录')
            if path:
                if var is output:path=str(Path(path)/('NFS提取_'+datetime.now().strftime('%Y%m%d_%H%M%S')))
                var.set(path)
        button=ttk.Button(grid,text='浏览…',command=browse)
        button.grid(row=row,column=2,padx=(8,0))
        controls.extend((entry,button))
    def browse_index():
        path = filedialog.askopenfilename(title='选择 packageindex', filetypes=[('NFS 索引', 'packageindex')])
        if path:
            source.set(path)
    index_button = ttk.Button(grid, text='选择索引…', command=browse_index)
    index_button.grid(row=0, column=3)
    controls.append(index_button)
    actions=ttk.Frame(frame)
    actions.pack(fill='x',pady=10)
    progress=ttk.Progressbar(frame,mode='indeterminate')
    progress.pack(fill='x')
    status=tk.StringVar(value='先选择客户端并读取目录；提取结果目录可在提取前选择。')
    ttk.Label(frame,textvariable=status,wraplength=1000).pack(anchor='w',pady=6)
    pane=ttk.Panedwindow(frame,orient='horizontal')
    pane.pack(fill='both',expand=True)
    left=ttk.Frame(pane)
    right=ttk.Frame(pane)
    pane.add(left,weight=3)
    pane.add(right,weight=2)
    ttk.Label(left,text='资源目录（Ctrl / Shift 多选；选中目录包含全部子文件）').pack(anchor='w',pady=(0,5))
    tree=ttk.Treeview(left,columns=('count','size'),selectmode='extended')
    tree.heading('#0',text='文件 / 目录')
    tree.heading('count',text='资源数')
    tree.heading('size',text='解压大小')
    tree.column('#0',width=330,minwidth=200)
    tree.column('count',width=70,minwidth=60,stretch=False,anchor='e')
    tree.column('size',width=95,minwidth=80,stretch=False,anchor='e')
    scroll=ttk.Scrollbar(left,orient='vertical',command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right',fill='y')
    tree.pack(fill='both',expand=True)
    ttk.Label(right,text='操作日志').pack(anchor='w',pady=(0,5))
    log=ScrolledText(right,width=38,height=10,state='disabled',font=('Consolas',9))
    log.pack(fill='both',expand=True)
    selection_text=tk.StringVar(value='尚未读取目录')
    ttk.Label(frame,textvariable=selection_text).pack(anchor='w',pady=(7,0))
    state={'busy':False,'inventory':None,'plan':None,'source':None}
    messages=queue.Queue()
    pages={}
    more={}

    def load_page(node):
        inventory=state['inventory']
        if inventory is None:return
        for child in tree.get_children(node):
            if child.startswith(('stub:','more:')):
                more.pop(child,None)
                tree.delete(child)
        children=inventory.ordered_children(node)
        start=pages.get(node,0)
        for child in children[start:start+500]:
            label=inventory.labels[child]
            if child=='d:named':label='named（已确认路径）'
            if child=='d:unknown':label='unknown（原名尚未确认）'
            tree.insert(node,'end',iid=child,text=label,values=(inventory.counts[child],size_label(inventory.sizes[child])))
            if child.startswith('d:') and inventory.children.get(child):
                tree.insert(child,'end',iid='stub:'+child,text='展开读取…')
        pages[node]=min(start+500,len(children))
        if pages[node]<len(children):
            marker='more:'+node
            more[marker]=node
            tree.insert(node,'end',iid=marker,text=f'双击加载更多（还剩 {len(children)-pages[node]} 项）')

    def open_folder(_event):
        node=tree.focus()
        if node.startswith('d:') and node not in pages:load_page(node)
    def double_click(event):
        node=tree.identify_row(event.y)
        if node in more:
            parent=more[node]
            load_page(parent)
            tree.focus(parent)
    def selection_changed(_event=None):
        inventory=state['inventory']
        if inventory is not None:
            selected=inventory.selected_keys(tree.selection())
            size=sum(inventory.rows[key]['bytes'] for key in selected)
            selection_text.set(f'已选择 {len(selected):,} 个资源，共 {size_label(size)}。目录选择包含尚未展开或尚未显示的文件。')
    tree.bind('<<TreeviewOpen>>',open_folder)
    tree.bind('<Double-1>',double_click)
    tree.bind('<<TreeviewSelect>>',selection_changed)

    class Writer:
        def write(self,text):
            if text:messages.put(('log',text))
        def flush(self):pass

    def enable():
        for control in controls:control.configure(state='disabled' if state['busy'] else 'normal')
        scan_button.configure(state='disabled' if state['busy'] else 'normal')
        ready=not state['busy'] and state['inventory'] is not None
        for button in (selected_button,all_button):button.configure(state='normal' if ready else 'disabled')

    def start_worker(action):
        state['busy']=True
        enable()
        progress.configure(mode='indeterminate', maximum=100, value=0)
        progress.start()
        def worker():
            try:
                with contextlib.redirect_stdout(Writer()),contextlib.redirect_stderr(Writer()):
                    kind,result=action()
                messages.put((kind,result))
            except Exception as error:messages.put(('error',str(error)))
        threading.Thread(target=worker,daemon=False).start()

    def choose_name_lists():
        paths = filedialog.askopenfilenames(
            title='选择原始路径清单',
            filetypes=[('名称清单', '*.txt *.txt.gz *.csv *.json *.jsonl'), ('全部文件', '*')],
        )
        if paths:
            manual_names.extend(path for path in map(Path, paths) if path not in manual_names)
            status.set(f'已添加 {len(manual_names)} 份名称清单。点击“读取 NFS 目录”重新核验。')

    def scan_clicked():
        if not source.get().strip():
            messagebox.showerror('未选择客户端','请选择客户端目录或其中的 packageindex 文件。')
            return
        src=Path(source.get()).resolve()
        plan=application_dir()/'.local/plans'/('scan-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8])
        state.update(inventory=None,plan=None,source=None)
        tree.delete(*tree.get_children())
        pages.clear()
        more.clear()
        status.set('正在读取 NFS 目录并从当前客户端恢复原始路径…')
        dictionaries = list(manual_names)
        def scan_action():
            summary=build_plan(
                src,plan,dictionaries,client_only=True,
                progress=lambda *update: messages.put(('progress',update)),
            )
            messages.put(('progress',('构建目录树',0,0)))
            return 'inventory',dict(inventory=Inventory(plan),plan=plan,source=src,summary=summary)
        start_worker(scan_action)

    dictionary_button = ttk.Button(actions, text='添加字典…', command=choose_name_lists)
    dictionary_button.pack(side='right')
    controls.append(dictionary_button)

    def extract_clicked(all_files):
        if state['inventory'] is None:return
        if not output.get().strip():
            messagebox.showerror('未选择输出目录','请选择新的提取结果目录。')
            return
        if Path(source.get()).resolve()!=state['source']:
            messagebox.showerror('客户端已变更','请重新读取当前客户端目录后再提取。')
            return
        selected=None if all_files else state['inventory'].selected_keys(tree.selection())
        if selected is not None and not selected:
            messagebox.showinfo('未选择资源','请在目录树中选择一个或多个文件/文件夹。')
            return
        src,plan,dest=state['source'],state['plan'],Path(output.get())
        status.set('正在全量提取并校验…' if all_files else f'正在提取 {len(selected):,} 个选中资源并校验…')
        def extraction_action():
            extract(src,plan,dest,selected)
            result=verify(dest)
            return 'extracted',dict(output=dest,checked=result['checked_files'])
        start_worker(extraction_action)

    scan_button=ttk.Button(actions,text='1. 读取 NFS 目录',command=scan_clicked)
    scan_button.pack(side='left',padx=(0,10))
    selected_button=ttk.Button(actions,text='2. 提取选中文件 / 目录',command=lambda:extract_clicked(False))
    selected_button.pack(side='left',padx=(0,10))
    all_button=ttk.Button(actions,text='全量提取',command=lambda:extract_clicked(True))
    all_button.pack(side='left')
    enable()

    def poll():
        try:
            while True:
                kind,value=messages.get_nowait()
                if kind=='progress':
                    stage, done, total = value
                    if total:
                        progress.stop()
                        progress.configure(mode='determinate', maximum=total, value=done)
                        status.set(f'{stage}  {done:,} / {total:,}  ({done/total:.0%})')
                    else:
                        if progress.cget('mode') != 'indeterminate':
                            progress.configure(mode='indeterminate', value=0)
                            progress.start()
                        status.set(stage + '…')
                    continue
                if kind=='log':
                    log.configure(state='normal')
                    log.insert('end',value)
                    log.see('end')
                    log.configure(state='disabled')
                    continue
                state['busy']=False
                progress.stop()
                progress.configure(mode='determinate', maximum=100,
                                   value=0 if kind=='error' else 100)
                if kind=='inventory':
                    state.update({key:value[key] for key in ('inventory','plan','source')})
                    inventory=state['inventory']
                    tree.insert('','end',iid='d:',text='全部资源',values=(len(inventory.rows),size_label(inventory.sizes['d:'])),open=True)
                    load_page('d:')
                    summary=value['summary']
                    status.set(f'目录读取完成：{len(inventory.rows):,} 个资源；{summary["confirmed_names"]:,} 个原名已确认，{summary["unresolved_names"]} 个未确认。请选择提取范围。')
                    selection_changed()
                elif kind=='extracted':
                    status.set(f'{value["checked"]:,} 个资源提取及校验完成：{value["output"]}')
                    messagebox.showinfo('提取完成',status.get())
                else:
                    status.set(value)
                    messagebox.showerror('操作未完成',value)
                enable()
        except queue.Empty:pass
        root.after(100,poll)
    def close():
        if state['busy']:messagebox.showinfo('任务进行中','请等待当前任务结束后再关闭。')
        else:root.destroy()
    root.protocol('WM_DELETE_WINDOW',close)
    root.after(100,poll)
    root.mainloop()
