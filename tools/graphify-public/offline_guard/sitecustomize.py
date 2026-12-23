import os,sys
def audit(event,args):
    if event in {'socket.connect','socket.connect_ex','socket.getaddrinfo','socket.gethostbyname','socket.gethostbyaddr','socket.getnameinfo','socket.sendto'}:
        with open(os.environ['GRAPHIFY_OFFLINE_AUDIT'],'a',encoding='utf-8') as f:f.write(event+'\n')
        raise PermissionError('Graphify experiment: socket network operation blocked')
sys.addaudithook(audit)
