#define _POSIX_C_SOURCE 200809L
#include "malmoi.h"
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef struct { Malmoi *engine; int id; int result; } Thread;
static void *run_thread(void *arg) {
    Thread *t=arg; MalmoiResult hit[2];size_t count=0;char query[64];
    snprintf(query,sizeof(query),"동시요청-%d",t->id);
    t->result=(malmoi_search(t->engine,query,hit,2,&count)==MALMOI_OK && count==1 &&
               !strcmp(hit[0].word,query) && hit[0].word_id==UINT32_MAX);
    return NULL;
}
int main(void) {
    Malmoi *engine=NULL;MalmoiResult hit[3];size_t count;int i,rc;long pid;char saved[128];
    pthread_t threads[8];Thread cases[8];
    assert(setenv("MALMOI_SEARCH_BACKEND","python",1)==0);
    assert(setenv("MALMOI_PYTHON_TIMEOUT_MS","400",1)==0);
    assert(unsetenv("MALMOI_PYTHON_FALLBACK")==0);
    assert(malmoi_open(&engine)==MALMOI_OK);
    assert(!strcmp(malmoi_search_mode(engine),"python-lexical"));
    count=99;assert(malmoi_search(engine,"",hit,3,&count)==MALMOI_ARGUMENT && count==0);
    count=99;assert(malmoi_search(engine,"테스트",NULL,0,&count)==MALMOI_OK && count==0);
    count=99;assert(malmoi_search(engine,"테스트",hit,101,&count)==MALMOI_LIMIT && count==0);
    count=99;assert(malmoi_search(engine,"\xff",hit,3,&count)==MALMOI_ARGUMENT && count==0);
    assert(malmoi_search(engine,"empty",hit,3,&count)==MALMOI_OK && count==0);
    assert(malmoi_search(engine,"한글 \"인용\" \\ slash\n줄",hit,3,&count)==MALMOI_OK && count==1);
    assert(!strcmp(hit[0].word,"한글 \"인용\" \\ slash\n줄"));
    strncpy(saved,hit[0].word,sizeof(saved)-1);saved[sizeof(saved)-1]='\0';
    {const char *old=hit[0].word;assert(malmoi_search(engine,"known",hit,3,&count)==MALMOI_OK && count==1);assert(!strcmp(old,saved));assert(hit[0].word_id!=UINT32_MAX);}
    assert(malmoi_search(engine,"pid",hit,3,&count)==MALMOI_OK && count==1);pid=strtol(hit[0].word+4,NULL,10);assert(pid>0);
    for(i=0;i<8;i++){cases[i].engine=engine;cases[i].id=i;cases[i].result=0;assert(!pthread_create(&threads[i],NULL,run_thread,&cases[i]));}
    for(i=0;i<8;i++){assert(!pthread_join(threads[i],NULL));assert(cases[i].result);}
    assert(malmoi_search(engine,"pid",hit,3,&count)==MALMOI_OK && strtol(hit[0].word+4,NULL,10)==pid);
    count=99;rc=malmoi_search(engine,"malformed",hit,3,&count);assert(rc==MALMOI_FORMAT && count==0);
    count=99;rc=malmoi_search(engine,"wrong-id",hit,3,&count);assert(rc==MALMOI_FORMAT && count==0);
    count=99;rc=malmoi_search(engine,"error",hit,3,&count);assert(rc==MALMOI_IO && count==0);
    count=99;rc=malmoi_search(engine,"die",hit,3,&count);assert(rc==MALMOI_IO && count==0);
    count=99;rc=malmoi_search(engine,"timeout",hit,3,&count);assert(rc==MALMOI_IO && count==0);
    assert(malmoi_search(engine,"pid",hit,3,&count)==MALMOI_OK && count==1);pid=strtol(hit[0].word+4,NULL,10);
    malmoi_close(engine);errno=0;assert(kill((pid_t)pid,0)==-1 && errno==ESRCH);
    assert(setenv("MALMOI_PYTHON_FALLBACK","1",1)==0);assert(malmoi_open(&engine)==MALMOI_OK);
    assert(malmoi_search(engine,"malformed",hit,3,&count)==MALMOI_OK);
    malmoi_close(engine);
    puts("Python IPC tests passed");return 0;
}
