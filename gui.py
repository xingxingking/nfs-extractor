"""Tk interface; all file work runs outside the UI thread."""
import contextlib
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from core import VERSION, run, application_dir, dictionary_inputs, read_json, dump


def launch():
    root=tk.Tk()
    root.title(f'NFS 资源提取工具 {VERSION}')
    root.geometry('960x760')
    root.minsize(860,700)
    frame=ttk.Frame(root,padding=18)
    frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='NFS 资源提取与目录恢复',font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w')
    ttk.Label(frame,text='选择客户端后，自动加载基础字典、扫描资源引用、补充新名称，再提取并校验。').pack(anchor='w',pady=(5,12))
    source,output=tk.StringVar(),tk.StringVar()
    settings=application_dir()/'.local/settings.json'
    try:configured=read_json(settings).get('dictionary_dir') if settings.is_file() else None
    except (OSError,ValueError):configured=None
    dictionary_dir=tk.StringVar(value=configured or str(application_dir()/'dictionaries'))
    controls=[]
    for title,variable in [('客户端目录（含 packageindex 和 nfs）',source),('新的结果目录',output),('自动字典目录（每次开始都会重新读取，新确认名称也会保存到这里）',dictionary_dir)]:
        ttk.Label(frame,text=title).pack(anchor='w')
        row=ttk.Frame(frame)
        row.pack(fill='x',pady=(3,9))
        entry=ttk.Entry(row,textvariable=variable)
        entry.pack(side='left',fill='x',expand=True)
        def select(var=variable):
            if var is not output:
                selected=filedialog.askdirectory(title='选择客户端目录' if var is source else '选择自动字典目录')
            else:
                selected=filedialog.askdirectory(title='选择保存位置；将在其中新建提取结果目录')
                if selected:
                    from datetime import datetime
                    selected=str(Path(selected)/('NFS提取_'+datetime.now().strftime('%Y%m%d_%H%M%S')))
            if selected:var.set(selected)
        button=ttk.Button(row,text='浏览…',command=select)
        button.pack(side='right',padx=(8,0))
        controls.extend((entry,button))
    ttk.Label(frame,text='已发现字典；无需手动寻找字典，也可额外添加已有文件').pack(anchor='w')
    files=[]
    displayed=[]
    names=tk.Listbox(frame,height=3,selectmode='extended')
    names.pack(fill='x',pady=4)
    def refresh():
        try:
            found=dictionary_inputs(files,Path(dictionary_dir.get()))
            displayed[:]=found
            names.delete(0,'end')
            for file in found:names.insert('end',('[额外] ' if file in files else '[自动] ')+str(file))
        except OSError as error:messagebox.showerror('字典目录',str(error))
    refresh()
    buttons=ttk.Frame(frame)
    buttons.pack(fill='x')
    def add():
        for item in filedialog.askopenfilenames(title='导入名称字典',filetypes=[('名称文件','*.txt *.json *.jsonl'),('所有文件','*.*')]):
            path=Path(item)
            if path not in files:
                files.append(path)
        refresh()
    def remove():
        for index in reversed(names.curselection()):
            if displayed[index] in files:files.remove(displayed[index])
        refresh()
    for title,callback in [('刷新字典目录',refresh),('额外添加字典',add),('移除额外字典',remove)]:
        button=ttk.Button(buttons,text=title,command=callback)
        button.pack(side='left',padx=(0,8))
        controls.append(button)
    recover=tk.BooleanVar(value=True)
    box=ttk.Checkbutton(frame,text='解压前自动搜名并补充字典：客户端程序 + 配置/布局/场景引用（推荐）',variable=recover)
    box.pack(anchor='w',pady=8)
    controls.append(box)
    progress=ttk.Progressbar(frame,mode='indeterminate')
    progress.pack(fill='x',pady=5)
    status=tk.StringVar(value='就绪；已有输出不会被覆盖或删除。')
    ttk.Label(frame,textvariable=status,wraplength=820).pack(anchor='w',pady=4)
    actions=ttk.Frame(frame)
    actions.pack(fill='x',pady=(4,8))
    log=ScrolledText(frame,height=6,state='disabled',font=('Consolas',10))
    log.pack(fill='both',expand=True,pady=4)
    messages=queue.Queue()
    state={'busy':False}
    class Writer:
        def write(self,text):
            if text:messages.put(('log',text))
        def flush(self):pass
    def start():
        if not source.get().strip() or not output.get().strip():
            messagebox.showerror('路径未选择','请选择客户端目录和新的结果目录。')
            return
        refresh()
        src,dest,dictionaries,expand,cache=Path(source.get()),Path(output.get()),list(files),recover.get(),Path(dictionary_dir.get())
        try:
            settings.parent.mkdir(parents=True,exist_ok=True)
            dump(settings,dict(dictionary_dir=str(cache)))
        except OSError:pass
        state['busy']=True
        for control in controls:control.configure(state='disabled')
        start_button.configure(state='disabled')
        progress.start()
        status.set('正在扫描、恢复名称、提取并校验，请查看下方日志。')
        def worker():
            try:
                with contextlib.redirect_stdout(Writer()),contextlib.redirect_stderr(Writer()):
                    run(src,dest,dictionaries,expand,cache,expand)
                messages.put(('done','全部资源已提取并通过校验。名称恢复统计请查看结果目录的 summary.json。'))
            except Exception as error:
                messages.put(('error',str(error)))
        threading.Thread(target=worker,daemon=False).start()
    start_button=ttk.Button(actions,text='开始提取并校验',command=start)
    start_button.pack(side='right')
    def poll():
        try:
            while True:
                kind,text=messages.get_nowait()
                if kind=='log':
                    log.configure(state='normal')
                    log.insert('end',text)
                    log.see('end')
                    log.configure(state='disabled')
                else:
                    state['busy']=False
                    progress.stop()
                    for control in controls:control.configure(state='normal')
                    start_button.configure(state='normal')
                    status.set(text)
                    if kind=='error':messagebox.showerror('提取未完成',text)
                    else:messagebox.showinfo('完成',text)
        except queue.Empty:pass
        root.after(100,poll)
    def close():
        if state['busy']:
            messagebox.showinfo('任务进行中','请等待当前任务结束后关闭窗口，避免留下不完整的提取结果。')
        else:root.destroy()
    root.protocol('WM_DELETE_WINDOW',close)
    root.after(100,poll)
    root.mainloop()
