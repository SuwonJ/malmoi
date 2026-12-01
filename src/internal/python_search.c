#define _POSIX_C_SOURCE 200809L
#include "python_search.h"
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
extern char **environ;

#define MAX_RESPONSE (1024U * 1024U)
#define MAX_QUERY 8192U
#define MAX_RESULTS 100U

typedef struct Owned { char *word; struct Owned *next; } Owned;
struct MalmoiPython {
    const VecDB *db; pthread_mutex_t lock; int fd; pid_t pid;
    unsigned long long next_id; long timeout_ms; char *python; char *script; Owned *owned;
};
static char *dupstr(const char *s) { size_t n=strlen(s)+1; char *p=malloc(n); if(p) memcpy(p,s,n); return p; }
static long long now_ms(void) { struct timespec t; if(clock_gettime(CLOCK_MONOTONIC,&t)) return -1; return (long long)t.tv_sec*1000+t.tv_nsec/1000000; }
static void stop_child(MalmoiPython *p) {
    int status,i; pid_t r;
    if(p->fd>=0) { shutdown(p->fd,SHUT_RDWR); close(p->fd); p->fd=-1; }
    if(p->pid<=0) return;
    for(i=0;i<20;i++) {
        r=waitpid(p->pid,&status,WNOHANG);
        if(r==p->pid || (r<0 && errno==ECHILD)) {p->pid=0;return;}
        {struct timespec t={0,10000000};nanosleep(&t,NULL);}
    }
    kill(p->pid,SIGTERM);
    for(i=0;i<20;i++) {
        r=waitpid(p->pid,&status,WNOHANG);
        if(r==p->pid || (r<0 && errno==ECHILD)) {p->pid=0;return;}
        {struct timespec t={0,10000000};nanosleep(&t,NULL);}
    }
    kill(p->pid,SIGKILL); while(waitpid(p->pid,&status,0)<0 && errno==EINTR){} p->pid=0;
}
static int start_child(MalmoiPython *p) {
    int pair[2],rc; posix_spawn_file_actions_t acts; pid_t pid; char *argv[4];
    if(p->fd>=0) return MALMOI_OK;
    if(socketpair(AF_UNIX,SOCK_STREAM,0,pair)) {fprintf(stderr,"malmoi: socketpair: %s\n",strerror(errno));return MALMOI_IO;}
    /* The host may have closed stdin/stdout; spawn actions must not alias them. */
    {int i;for(i=0;i<2;i++)if(pair[i]<3){int fd=fcntl(pair[i],F_DUPFD,3);if(fd<0){close(pair[0]);close(pair[1]);return MALMOI_IO;}close(pair[i]);pair[i]=fd;}}
#ifdef SO_NOSIGPIPE
    {int yes=1; if(setsockopt(pair[0],SOL_SOCKET,SO_NOSIGPIPE,&yes,sizeof(yes))) {close(pair[0]);close(pair[1]);return MALMOI_IO;}}
#endif
    if(fcntl(pair[0],F_SETFD,FD_CLOEXEC)<0 || fcntl(pair[1],F_SETFD,FD_CLOEXEC)<0) {close(pair[0]);close(pair[1]);return MALMOI_IO;}
    if(posix_spawn_file_actions_init(&acts)) {close(pair[0]);close(pair[1]);return MALMOI_IO;}
    rc=posix_spawn_file_actions_adddup2(&acts,pair[1],STDIN_FILENO);
    if(!rc) rc=posix_spawn_file_actions_adddup2(&acts,pair[1],STDOUT_FILENO);
    if(!rc) rc=posix_spawn_file_actions_addclose(&acts,pair[0]);
    if(!rc) rc=posix_spawn_file_actions_addclose(&acts,pair[1]);
    argv[0]=p->python;argv[1]=(char *)"-u";argv[2]=p->script;argv[3]=NULL;
    if(!rc) rc=posix_spawnp(&pid,p->python,&acts,NULL,argv,environ);
    posix_spawn_file_actions_destroy(&acts); close(pair[1]);
    if(rc) {fprintf(stderr,"malmoi: cannot start Python worker: %s\n",strerror(rc));close(pair[0]);return MALMOI_IO;}
    if(fcntl(pair[0],F_SETFL,fcntl(pair[0],F_GETFL,0)|O_NONBLOCK)<0) {kill(pid,SIGKILL);while(waitpid(pid,NULL,0)<0&&errno==EINTR){}close(pair[0]);return MALMOI_IO;}
    p->fd=pair[0];p->pid=pid;return MALMOI_OK;
}
static int ready(int fd,short event,long long deadline) {
    struct pollfd f; long long left; int r;
    f.fd=fd;f.events=event;f.revents=0;
    do {left=deadline-now_ms();if(left<=0)return 0;r=poll(&f,1,left>2147483647LL?2147483647:(int)left);} while(r<0&&errno==EINTR);
    return r>0 && (f.revents&event)!=0;
}
static int write_all(int fd,const char *s,size_t n,long long deadline) {
    size_t pos=0;ssize_t r;sigset_t mask,old,pending;int had_pending,ok=0;
    sigemptyset(&mask);sigaddset(&mask,SIGPIPE);
    if(pthread_sigmask(SIG_BLOCK,&mask,&old))return 0;
    sigpending(&pending);had_pending=sigismember(&pending,SIGPIPE);
    while(pos<n) {
        if(!ready(fd,POLLOUT,deadline))goto done;
        r=write(fd,s+pos,n-pos);
        if(r<0&&(errno==EINTR||errno==EAGAIN||errno==EWOULDBLOCK))continue;
        if(r<=0)goto done;
        pos+=(size_t)r;
    }
    ok=1;
done:
    if(!had_pending&&!sigismember(&old,SIGPIPE)) {
        int signal_number;
        if(!sigpending(&pending) && sigismember(&pending,SIGPIPE))
            (void)sigwait(&mask,&signal_number);
    }
    pthread_sigmask(SIG_SETMASK,&old,NULL);return ok;
}
static int read_line(int fd,char **out,long long deadline) {
    size_t cap=4096,n=0;char *s=malloc(cap);ssize_t r;
    if(!s)return MALMOI_MEMORY;
    while(n<MAX_RESPONSE) {
        char c;if(!ready(fd,POLLIN,deadline)){free(s);return MALMOI_IO;}
        r=read(fd,&c,1);if(r<0&&(errno==EINTR||errno==EAGAIN||errno==EWOULDBLOCK))continue;if(r!=1){free(s);return MALMOI_IO;}
        if(c=='\0'){free(s);return MALMOI_FORMAT;}
        if(c=='\n'){s[n]='\0';*out=s;return MALMOI_OK;}
        if(n+1>=cap){char *tmp;cap*=2;if(cap>MAX_RESPONSE+1)cap=MAX_RESPONSE+1;tmp=realloc(s,cap);if(!tmp){free(s);return MALMOI_MEMORY;}s=tmp;}
        s[n++]=c;
    }free(s);return MALMOI_LIMIT;
}
/* Validate UTF-8 and reject malformed scalar values, independently of locale. */
static int valid_utf8(const char *text,int require_content) {
    const unsigned char *s=(const unsigned char *)text;size_t i=0,n;int content=0;
    if(!text)return 0;
    n=strlen(text);
    while(i<n){unsigned char c=s[i++];unsigned need,j;unsigned cp;
        if(c>=0x80 || (c!=' '&&c!='\t'&&c!='\r'&&c!='\n'))content=1;
        if(c<0x80)continue;
        if(c>=0xc2&&c<=0xdf){cp=c&31U;need=1;}else if(c>=0xe0&&c<=0xef){cp=c&15U;need=2;}else if(c>=0xf0&&c<=0xf4){cp=c&7U;need=3;}else return 0;
        if(need>n-i)return 0;
        for(j=0;j<need;j++){c=s[i++];if((c&192U)!=128U)return 0;cp=(cp<<6)|(c&63U);}
        if((need==1&&cp<128)||(need==2&&cp<2048)||(need==3&&cp<65536)||cp>0x10ffff||(cp>=0xd800&&cp<=0xdfff))return 0;
    }return !require_content||content;
}
static char *request_json(unsigned long long id,const char *q,size_t k) {
    size_t i,n=strlen(q),pos=0,cap=6*n+128; char *s=malloc(cap);int w;
    static const char hex[]="0123456789abcdef";
    if(!s)return NULL;
    w=snprintf(s,cap,"{\"id\":%llu,\"query\":\"",id);if(w<0||(size_t)w>=cap){free(s);return NULL;}pos=(size_t)w;
    for(i=0;i<n;i++){unsigned char c=(unsigned char)q[i];
        if(c=='"'||c=='\\'){s[pos++]='\\';s[pos++]=(char)c;}
        else if(c<0x20){s[pos++]='\\';s[pos++]='u';s[pos++]='0';s[pos++]='0';s[pos++]=hex[c>>4];s[pos++]=hex[c&15];}
        else s[pos++]=(char)c;
    }
    w=snprintf(s+pos,cap-pos,"\",\"limit\":%zu}\n",k);if(w<0||(size_t)w>=cap-pos){free(s);return NULL;}return s;
}
static void ws(const char **p){while(**p==' '||**p=='\t'||**p=='\r'||**p=='\n')++*p;}
static int literal(const char **p,const char *s){size_t n=strlen(s);ws(p);if(strncmp(*p,s,n))return 0;*p+=n;return 1;}
static int hex4(const char **p,unsigned *out){int i;unsigned x=0;for(i=0;i<4;i++){unsigned char c=(unsigned char)**p;unsigned v;if(!c)return 0;if(c>='0'&&c<='9')v=c-'0';else if(c>='a'&&c<='f')v=c-'a'+10;else if(c>='A'&&c<='F')v=c-'A'+10;else return 0;x=(x<<4)|v;++*p;}*out=x;return 1;}
static char *json_string(const char **p) {
    size_t n=0,cap;char *s;ws(p);if(**p!='"')return NULL;++*p;cap=strlen(*p)+1;s=malloc(cap);if(!s)return NULL;
    while(**p && **p!='"') {unsigned char c=(unsigned char)*(*p)++;unsigned cp;
        if(c<0x20){free(s);return NULL;}
        if(c!='\\'){s[n++]=(char)c;continue;}
        c=(unsigned char)*(*p)++;if(!c){free(s);return NULL;}
        if(c=='"'||c=='\\'||c=='/')s[n++]=(char)c;
        else if(c=='b')s[n++]='\b';else if(c=='f')s[n++]='\f';else if(c=='n')s[n++]='\n';else if(c=='r')s[n++]='\r';else if(c=='t')s[n++]='\t';
        else if(c=='u') {if(!hex4(p,&cp)||!cp){free(s);return NULL;}
            if(cp>=0xd800&&cp<=0xdbff){unsigned lo;if((*p)[0]!='\\'||(*p)[1]!='u'){free(s);return NULL;}*p+=2;if(!hex4(p,&lo)||lo<0xdc00||lo>0xdfff){free(s);return NULL;}cp=0x10000+((cp-0xd800)<<10)+(lo-0xdc00);}
            else if(cp>=0xdc00&&cp<=0xdfff){free(s);return NULL;}
            if(cp<0x80)s[n++]=(char)cp;else if(cp<0x800){s[n++]=(char)(0xc0|(cp>>6));s[n++]=(char)(0x80|(cp&63));}else if(cp<0x10000){s[n++]=(char)(0xe0|(cp>>12));s[n++]=(char)(0x80|((cp>>6)&63));s[n++]=(char)(0x80|(cp&63));}else{s[n++]=(char)(0xf0|(cp>>18));s[n++]=(char)(0x80|((cp>>12)&63));s[n++]=(char)(0x80|((cp>>6)&63));s[n++]=(char)(0x80|(cp&63));}
        } else {free(s);return NULL;}
    }
    if(**p!='"'){free(s);return NULL;}++*p;s[n]='\0';if(!valid_utf8(s,1)){free(s);return NULL;}return s;
}
static int json_number(const char **p,double *out) {
    const char *s;double n=0,scale=1;int sign=1,exp=0,expsign=1,digits=0;ws(p);s=*p;
    if(*s=='-'){sign=-1;s++;}if(*s<'0'||*s>'9')return 0;
    if(*s=='0'){s++;if(*s>='0'&&*s<='9')return 0;}else while(*s>='0'&&*s<='9'){n=n*10+(*s++-'0');digits++;if(digits>310)return 0;}
    if(*s=='.'){s++;if(*s<'0'||*s>'9')return 0;while(*s>='0'&&*s<='9'){scale*=.1;n+=(*s++-'0')*scale;}}
    if(*s=='e'||*s=='E'){s++;if(*s=='+'||*s=='-'){if(*s=='-')expsign=-1;s++;}if(*s<'0'||*s>'9')return 0;while(*s>='0'&&*s<='9'){if(exp>1000)return 0;exp=exp*10+(*s++-'0');}}
    n=sign*n*pow(10.0,expsign*exp);if(!isfinite(n))return 0;*out=n;*p=s;return 1;
}
static void free_nodes(Owned *p){while(p){Owned *next=p->next;free(p->word);free(p);p=next;}}
/* Only the exact documented response schema is accepted, including request ID. */
static int parse_response(MalmoiPython *p,const char *s,unsigned long long id,MalmoiResult *out,size_t k,size_t *count) {
    const char *cursor=s;double value;size_t n=0;Owned *head=NULL;int ok=0;MalmoiResult temp[MAX_RESULTS];
    if(!literal(&cursor,"{\"id\":"))goto end;
    {char *end;unsigned long long got;ws(&cursor);if(*cursor<'0'||*cursor>'9')goto end;errno=0;got=strtoull(cursor,&end,10);if(errno||end==cursor||got!=id)goto end;cursor=end;}
    if(literal(&cursor,",\"ok\":false,\"error\":")) {
        char *error=json_string(&cursor);
        if(error && literal(&cursor,"}")) {ws(&cursor);if(!*cursor){fprintf(stderr,"malmoi: Python worker error: %s\n",error);free(error);return MALMOI_IO;}}
        free(error);goto end;
    }
    if(!literal(&cursor,",\"ok\":true,\"results\":["))goto end;
    ws(&cursor);
    while(*cursor!=']'){
        Owned *node;uint32_t word_id=UINT32_MAX;VecDBWord entry;char *word;
        if(n>=k||n>=MAX_RESULTS||!literal(&cursor,"{\"word\":"))goto end;
        word=json_string(&cursor);if(!word)goto end;
        if(!literal(&cursor,",\"score\":")||!json_number(&cursor,&value)||value<0||value>2.000001||!literal(&cursor,"}")){free(word);goto end;}
        {Owned *seen;for(seen=head;seen;seen=seen->next)if(!strcmp(seen->word,word)){free(word);goto end;}}
        if(n && value>(double)temp[n-1].score+0.000001){free(word);goto end;}
        node=malloc(sizeof(*node));if(!node){free(word);goto end;}node->word=word;node->next=head;head=node;
        if(vecdb_find_word(p->db,word,&word_id)==VECDB_OK && vecdb_word(p->db,word_id,&entry)==VECDB_OK){temp[n].word_id=word_id;temp[n].word=entry.word;temp[n].key=entry.key;}
        else {temp[n].word_id=UINT32_MAX;temp[n].word=word;temp[n].key=word;}
        temp[n].score=(float)value;n++;ws(&cursor);
        if(*cursor==','){cursor++;ws(&cursor);if(*cursor==']')goto end;continue;}if(*cursor!=']')goto end;
    }
    if(!literal(&cursor,"]}"))goto end;
    ws(&cursor);
    if(*cursor)goto end;
    if(n)memcpy(out,temp,n*sizeof(*out));
    *count=n;
    if(head){Owned *tail=head;while(tail->next)tail=tail->next;tail->next=p->owned;p->owned=head;head=NULL;}
    ok=1;
end:free_nodes(head);return ok?MALMOI_OK:MALMOI_FORMAT;
}
int malmoi_python_open(MalmoiPython **out,const VecDB *db) {
    const char *python=getenv("MALMOI_PYTHON_EXECUTABLE"),*script=getenv("MALMOI_PYTHON_WORKER"),*timeout=getenv("MALMOI_PYTHON_TIMEOUT_MS");MalmoiPython *p;char *end;long n=180000;
    if(!out||!db)return MALMOI_ARGUMENT;
    *out=NULL;
    if(!script||!*script)return MALMOI_CONFIG;
    if(timeout&&*timeout){errno=0;n=strtol(timeout,&end,10);if(errno||*end||n<1||n>3600000)return MALMOI_CONFIG;}
    p=calloc(1,sizeof(*p));if(!p)return MALMOI_MEMORY;p->fd=-1;p->db=db;p->timeout_ms=n;p->python=dupstr(python&&*python?python:"python3");p->script=dupstr(script);
    if(!p->python||!p->script){free(p->python);free(p->script);free(p);return MALMOI_MEMORY;}
    if(pthread_mutex_init(&p->lock,NULL)){free(p->python);free(p->script);free(p);return MALMOI_IO;}
    *out=p;return MALMOI_OK;
}
void malmoi_python_close(MalmoiPython *p){if(!p)return;pthread_mutex_lock(&p->lock);stop_child(p);free_nodes(p->owned);pthread_mutex_unlock(&p->lock);pthread_mutex_destroy(&p->lock);free(p->python);free(p->script);free(p);}
int malmoi_python_search(MalmoiPython *p,const char *query,MalmoiResult *out,size_t k,size_t *count) {
    int rc;char *request=NULL,*response=NULL;long long deadline;unsigned long long id;
    if(!count)return MALMOI_ARGUMENT;
    *count=0;
    if(!p||!query||(!out&&k)||!valid_utf8(query,1))return MALMOI_ARGUMENT;
    if(strlen(query)>MAX_QUERY||k>MAX_RESULTS)return MALMOI_LIMIT;
    if(!k)return MALMOI_OK;
    if(pthread_mutex_lock(&p->lock))return MALMOI_IO;
    rc=start_child(p);if(rc)goto done;id=++p->next_id;if(id>9223372036854775807ULL){p->next_id=id=1;}
    request=request_json(id,query,k);if(!request){rc=MALMOI_MEMORY;goto done;}deadline=now_ms()+p->timeout_ms;
    if(!write_all(p->fd,request,strlen(request),deadline)){fprintf(stderr,"malmoi: worker request failed or timed out\n");rc=MALMOI_IO;goto fail;}
    rc=read_line(p->fd,&response,deadline);if(rc){fprintf(stderr,"malmoi: worker response failed or timed out\n");goto fail;}
    rc=parse_response(p,response,id,out,k,count);if(rc)goto fail;
    goto done;
fail:stop_child(p);
done:free(request);free(response);pthread_mutex_unlock(&p->lock);return rc;
}
