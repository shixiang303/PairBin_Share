# PairBin_Share - LAN temporary file relay
# Copyright (C) 2025 ShiXiang_Ring
# SPDX-License-Identifier: AGPL-3.0-or-later
from flask import Flask,send_from_directory,request,jsonify,render_template
import os,threading,time
import shutil
from werkzeug.utils import secure_filename
app=Flask(__name__)

ipuser=[]
number=[]
tem=[]
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/<path:path>")
def sharemain(path):

    if path not in number:
        number.append(path)
    os.makedirs(f"./{path}",exist_ok=True)
    filelist=os.listdir(f"./{path}")
    filename=""
    for fl in filelist:
        filename=filename + f'<a href="/see/{path}/{fl}" id="downloaddiv">{fl}</a>'
    return render_template("ShareHost.html",filename=filename)

@app.route("/see/<path:path>")
def downld(path):
    target = os.path.realpath(os.path.join(os.path.realpath("."), path))

    if not target.startswith(os.path.realpath(".") + os.sep):
        return "404"

    return send_from_directory(os.path.dirname(path),os.path.basename(path))

@app.route("/post/<path:path>",methods=["POST"])
def postfile(path):
    f=request.files["file"]
    dirnb=path
    os.makedirs(f"./{dirnb}",exist_ok=True)
    f.save(os.path.join(os.path.join(".",dirnb),f.filename))
    filelist=os.listdir(dirnb)
    filename="" 
    for fl in filelist:
        filename=filename + f"<button>{fl}</button>"
    return render_template("ShareHost.html",filename=filename)

@app.route("/life/<path:path>",methods=["POST"])
def life(path):
    global tem
    if path not in tem:
        tem.append(path)
    return ""

def timeup():
    global tem,number
    while True:
        tem1=[]
        time.sleep(60)

        for i in number:
            if i not in tem:
                tem1.append(i)
        tem.clear()
        print("将要删除：")
        print(tem1)
        for i in tem1:
            number.remove(i)
            delpath=os.path.abspath(os.path.join("./",i))
            if delpath.startswith(os.path.realpath(".")+ os.sep):
                try:
                    shutil.rmtree(delpath)
                except:
                    pass
if __name__=="__main__":
    print("ShiXiang_Ring创作")
    threading.Thread(target=timeup, daemon=True).start()
    app.run(host="0.0.0.0",port="80",debug=False)
