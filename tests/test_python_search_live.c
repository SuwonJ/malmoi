#include "malmoi.h"
#include <stdio.h>
#include <string.h>
int main(void) {
    static const char *queries[]={"의도적으로 관심을 돌려 핵심을 흐리는 행동", "한곳에 있지 못하고 주변을 계속 왔다 갔다 함", "거칠지는 않지만 작은 요철이 느껴지는 표면"};
    Malmoi *m=NULL;MalmoiResult out[10];size_t i,j,n;int rc=malmoi_open(&m);
    if(rc){fprintf(stderr,"open: %s\n",malmoi_error_string(rc));return rc;}
    for(i=0;i<sizeof(queries)/sizeof(queries[0]);i++){
        rc=malmoi_search(m,queries[i],out,10,&n);if(rc){fprintf(stderr,"search: %s\n",malmoi_error_string(rc));malmoi_close(m);return rc;}
        for(j=0;j<n;j++)printf("%zu\t%s\t%.9g\t%u\n",i,out[j].key,(double)out[j].score,(unsigned)out[j].word_id);
    }
    malmoi_close(m);return 0;
}
