#include "malmoi_bridge.h"
#include "malmoi_refine.h"

#include "malmoi.h"
#include "game.h"

#include <stdio.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define RESULT_LIMIT 10
#define HINT_POOL_SIZE 32
#define CARD_COUNT 3

/* Read one UTF-8 line. An overlong input is discarded, not truncated. */
static int read_line(const char *prompt, char *buffer, size_t capacity) {
    size_t length;
    int ch;

    if (capacity < 2) return 0;
    fputs(prompt, stdout);
    fflush(stdout);
    if (!fgets(buffer, (int)capacity, stdin)) return 0;

    length = strcspn(buffer, "\r\n");
    if (buffer[length] == '\0' && length == capacity - 1) {
        while ((ch = getchar()) != '\n' && ch != EOF) { }
        fputs("입력이 너무 깁니다.\n", stderr);
        buffer[0] = '\0';
        return 1;
    }
    buffer[length] = '\0';
    return 1;
}

static void show_results(const MalmoiResult *results, size_t count) {
    size_t i;
    if (!count) {
        puts("검색 결과가 없습니다.");
        return;
    }
    for (i = 0; i < count; ++i) {
        printf("%zu. %s (점수 %.4f)\n", i + 1, results[i].word,
               (double)results[i].score);
    }
}

static void run_search(const Malmoi *engine, int similar) {
    char input[8194];
    MalmoiResult results[RESULT_LIMIT];
    size_t count = 0;
    int status;

    if (!read_line(similar ? "단어: " : "설명: ", input, sizeof(input))) return;
    if (!input[0]) return;

    if (similar) {
        status = malmoi_similar(engine, input, results, RESULT_LIMIT, &count);
    } else {
        status = malmoi_search(engine, input, results, RESULT_LIMIT, &count);
    }
    if (status != MALMOI_OK) {
        fprintf(stderr, "검색 오류: %s\n", malmoi_error_string(status));
        return;
    }
    show_results(results, count);
}

static void run_game(const Malmoi *engine) {
    const char *answer = getenv("MALLANGI_ANSWER");
    GameState game = {0};
    const char *sense_text=getenv("MALLANGI_SENSE_ID");
    int started;
    if(!answer||!answer[0])answer="이슬비";
    if(sense_text&&sense_text[0]){
        char *end;long long sid;errno=0;sid=strtoll(sense_text,&end,10);
        if(errno||*end){fputs("MALLANGI_SENSE_ID가 올바른 정수가 아닙니다.\n",stderr);return;}
        started=game_start_sense(&game,engine,answer,(int64_t)sid);
    }else started=game_start(&game,engine,answer);
    if(!started){fputs("게임 준비 실패: 정답 표제어·뜻풀이 ID와 힌트 후보를 확인하세요.\n",stderr);return;}
    puts("\n[말랑이] 힌트 단어");
    for(int i=0;i<game.cardCount;i++)printf("%d. %s (유사도 %.4f)\n",i+1,game.cards[i].word,game.cards[i].similarity);

    while (!game.finished) {
        char guess[MALLANGI_WORD_BYTES];
        GameResult result;
        printf("남은 횟수: %d\n", game.attempts);
        if (!read_line("추측 단어 (빈 입력으로 나가기): ", guess, sizeof(guess))) return;
        if (!guess[0]) return;
        result = submit_guess(&game, guess);
        switch (result.status) {
            case GUESS_CORRECT: puts("정답입니다!"); break;
            case GUESS_WRONG:
                printf("아닙니다. 유사도: %.4f\n", result.similarity);
                break;
            case GUESS_DUPLICATE: puts("이미 입력한 단어입니다."); break;
            case GUESS_UNKNOWN: puts("사전에 없거나 유효한 벡터가 없는 단어입니다."); break;
            case GUESS_INVALID: puts("입력이 올바르지 않습니다."); break;
            case GUESS_FINISHED: puts("게임이 끝났습니다."); break;
            default:
                fprintf(stderr, "게임 오류: %s\n",
                        malmoi_error_string(result.engineStatus));
                return;
        }
    }
    if (!game.won) printf("정답: %s\n", game.answer);
}

static void run_bridge(const Malmoi *engine) {
    char from[256], to[256];
    MalmoiBridgeOptions options;
    MalmoiStep path[16];
    size_t count = 0, i;
    int status;

    if (!read_line("출발 단어: ", from, sizeof(from)) || !from[0]) return;
    if (!read_line("도착 단어: ", to, sizeof(to)) || !to[0]) return;
    malmoi_bridge_default_options(&options);
    status = malmoi_bridge(engine, from, to, &options, path, 16, &count);
    if (status != MALMOI_OK) {
        fprintf(stderr, "다리 놓기 오류: %s\n", malmoi_error_string(status));
        return;
    }
    if (!count) {
        puts("연결을 찾지 못했습니다.");
        return;
    }
    printf("%s", path[0].word);
    for (i = 1; i < count; ++i)
        printf(" -> %s (%.3f)", path[i].word, (double)path[i].score);
    printf("\n");
}

/* 반복 표현 다듬기: 단락에서 반복된 단어를 골라 비슷한 단어로 바꿔요. */
static void run_refine(const Malmoi *engine) {
    static char text[MALMOI_REFINE_TEXT_MAX + 2];
    static char revised[MALMOI_REFINE_TEXT_MAX * 2];
    MalmoiRepeat repeats[RESULT_LIMIT];
    MalmoiRefineOptions options;
    char choice[256];
    size_t count = 0, i;
    int status;

    puts("다듬을 단락을 한 줄로 입력하세요. (빈 줄: 돌아가기)");
    if (!read_line("> ", text, sizeof(text)) || !text[0]) return;
    malmoi_refine_default_options(&options);
    options.suggestions = 0;   /* 추천은 뜻을 고른 뒤에 찾아요 */

    while (1) {
        unsigned char which[MALMOI_REFINE_MAX_SPANS];
        MalmoiMeaning meanings[12];
        size_t meaning_count = 0;
        int64_t sense_id = -1;
        MalmoiRepeat *repeat;
        const char *replacement;
        char *end;
        unsigned long pick;

        status = malmoi_refine_find(engine, text, &options, repeats, RESULT_LIMIT, &count);
        if (status != MALMOI_OK) {
            fprintf(stderr, "반복 표현 찾기 오류: %s\n", malmoi_error_string(status));
            return;
        }
        if (!count) {
            puts("\n반복되는 단어가 없습니다.");
            break;
        }
        puts("\n반복되는 단어:");
        for (i = 0; i < count; ++i) {
            size_t j;
            printf("%lu. %s (%lu번)", (unsigned long)(i + 1), repeats[i].word,
                   (unsigned long)repeats[i].count);
            for (j = 0; j < repeats[i].suggestion_count; ++j)
                printf("%s%s", j ? ", " : "  -> 추천: ", repeats[i].suggestions[j]);
            printf("\n");
        }

        /* 1) 단어 고르기 */
        if (!read_line("다듬을 단어 번호 (빈 줄: 끝내기): ", choice, sizeof(choice)) || !choice[0]) break;
        pick = strtoul(choice, &end, 10);
        if (*end || pick < 1 || pick > count) {
            puts("목록에 있는 번호를 입력하세요.");
            continue;
        }
        repeat = &repeats[pick - 1];

        /* 2) 어떤 뜻으로 썼는지 고르기 (뜻이 하나면 바로 그 뜻) */
        if (malmoi_refine_meanings(engine, repeat->word, meanings, 12, &meaning_count) == MALMOI_OK &&
            meaning_count) {
            if (meaning_count == 1) {
                sense_id = meanings[0].sense_id;
            } else {
                printf("'%s'의 뜻:\n", repeat->word);
                for (i = 0; i < meaning_count; ++i)
                    printf("  %lu) %s\n", (unsigned long)(i + 1), meanings[i].definition);
                if (!read_line("어떤 뜻으로 썼나요? (번호, 빈 줄: 뜻 상관없이): ", choice, sizeof(choice)))
                    break;
                pick = strtoul(choice, &end, 10);
                if (choice[0] && !*end && pick >= 1 && pick <= meaning_count)
                    sense_id = meanings[pick - 1].sense_id;
            }
        }
        status = malmoi_refine_suggest(engine, repeat, sense_id, 5);
        if (status != MALMOI_OK || !repeat->suggestion_count)
            puts("추천 단어를 찾지 못했습니다. 바꿀 단어를 직접 입력하세요.");

        /* 3) 바꿀 단어 고르기 */
        for (i = 0; i < repeat->suggestion_count; ++i)
            printf("  %lu) %s (%.3f)\n", (unsigned long)(i + 1), repeat->suggestions[i],
                   (double)repeat->scores[i]);
        if (!read_line("바꿀 단어 번호 또는 직접 입력 (빈 줄: 취소): ", choice, sizeof(choice)) || !choice[0])
            continue;
        pick = strtoul(choice, &end, 10);
        if (!*end && pick >= 1 && pick <= repeat->suggestion_count)
            replacement = repeat->suggestions[pick - 1];
        else
            replacement = choice;
        if (strlen(replacement) >= MALMOI_REFINE_WORD_MAX) {
            puts("단어가 너무 깁니다.");
            continue;
        }

        /* 4) 바꿀 위치 고르기 */
        for (i = 0; i < repeat->span_count; ++i) {
            const MalmoiSpan *span = &repeat->spans[i];
            printf("  %lu) %.*s\n", (unsigned long)(i + 1),
                   (int)(span->length + span->tail), text + span->start);
        }
        {
            char where[256];
            char word[MALMOI_REFINE_WORD_MAX];
            memcpy(word, replacement, strlen(replacement) + 1);   /* choice를 다시 쓰기 전에 복사 */
            if (!read_line("바꿀 위치 (예: 2,3 / a: 전부 / 빈 줄: 첫 번째만 남기고 전부): ",
                           where, sizeof(where)))
                break;
            memset(which, 0, sizeof(which));
            if (!where[0]) {
                for (i = 1; i < repeat->span_count; ++i) which[i] = 1;
            } else if (!strcmp(where, "a")) {
                for (i = 0; i < repeat->span_count; ++i) which[i] = 1;
            } else {
                char *p = where;
                while (*p) {
                    unsigned long n = strtoul(p, &end, 10);
                    if (end == p) { ++p; continue; }
                    if (n >= 1 && n <= repeat->span_count) which[n - 1] = 1;
                    p = end;
                }
            }
            status = malmoi_refine_apply(text, repeat, which, word, revised, sizeof(revised));
        }
        if (status != MALMOI_OK || strlen(revised) > MALMOI_REFINE_TEXT_MAX) {
            fprintf(stderr, "바꾸기 실패: %s\n", malmoi_error_string(status ? status : MALMOI_LIMIT));
            continue;
        }
        memcpy(text, revised, strlen(revised) + 1);
        printf("\n다듬은 글:\n%s\n", text);
    }
    printf("\n최종 글:\n%s\n", text);
}

int main(void) {
    Malmoi *engine = NULL;
    char choice[16];
    int status = malmoi_open(&engine);
    if (status != MALMOI_OK) {
        fprintf(stderr, "사전 열기 실패: %s\n", malmoi_error_string(status));
        if (status == MALMOI_CONFIG)
            fputs("선택한 검색기의 빌드 옵션과 모델·인덱스 경로를 확인하세요.\n", stderr);
        return 1;
    }

    printf("사전: %s\n역방향 검색 백엔드: %s\n유사어·게임: %s\n",malmoi_data_path(engine),malmoi_search_mode(engine),!strcmp(malmoi_search_mode(engine),"native-index")?"전체 사전 뜻풀이 TF-IDF + Kiwi BM25":"기존 MLM 저장 벡터");
    if(!strcmp(malmoi_search_mode(engine),"lexical"))
        fputs("주의: 구형 문자 검색입니다. 전체 어종 검색은 cmake --preset team 빌드를 사용하세요.\n",stderr);

    srand((unsigned int)time(NULL));
    while (1) {
        puts("\nMalmoi\n1. 뜻풀이 역검색 (선택된 역검색 백엔드)\n2. 유사어 (현재 엔진의 단어 유사도)\n3. 말랑이\n4. 단어 사이 다리 놓기\n5. 반복 표현 다듬기\n0. 종료");
        if (!read_line("선택: ", choice, sizeof(choice))) break;
        if (!strcmp(choice, "0")) break;
        if (!strcmp(choice, "1")) run_search(engine, 0);
        else if (!strcmp(choice, "2")) run_search(engine, 1);
        else if (!strcmp(choice, "3")) run_game(engine);
        else if (!strcmp(choice, "4")) run_bridge(engine);
        else if (!strcmp(choice, "5")) run_refine(engine);
        else puts("0~5 중에서 선택하세요.");
    }
    malmoi_close(engine);
    return 0;
}
