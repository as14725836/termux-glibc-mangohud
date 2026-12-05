/*
 * Minimal ICU compatibility layer for AdvHD games.
 * The games only need default locale plus UTF-16 code-point iteration.
 * No CRT allocation or dynamic imports are used.
 */

#include <stddef.h>
#include <stdint.h>

typedef uint16_t UChar;
typedef int32_t UErrorCode;

typedef struct
{
    const UChar *text;
    int32_t length;
} mini_UText;

typedef struct
{
    mini_UText *utext;
    const UChar *text;
    int32_t length;
    int32_t index;
} mini_UBreakIterator;

#define U_ZERO_ERROR 0
#define UBRK_DONE (-1)
#define MAX_UTEXTS 32
#define MAX_BREAKS 32

static mini_UText utexts[MAX_UTEXTS];
static mini_UBreakIterator breaks[MAX_BREAKS];
static unsigned int next_utext;
static unsigned int next_break;

static int32_t mini_len( const UChar *text, int32_t length )
{
    int32_t i;

    if (length >= 0) return length;
    if (!text) return 0;
    for (i = 0; text[i]; i++) /* nothing */;
    return i;
}

static int mini_is_high( UChar c )
{
    return c >= 0xd800 && c <= 0xdbff;
}

static int mini_is_low( UChar c )
{
    return c >= 0xdc00 && c <= 0xdfff;
}

static int32_t mini_step( const UChar *text, int32_t index, int32_t length )
{
    if (index + 1 < length && mini_is_high(text[index]) && mini_is_low(text[index + 1]))
        return 2;
    return 1;
}

const char *uloc_getDefault(void)
{
    return "ja_JP";
}

mini_UBreakIterator *ubrk_open( int type, const char *locale,
                                const UChar *text, int32_t length,
                                UErrorCode *status )
{
    mini_UBreakIterator *iter = &breaks[next_break++ % MAX_BREAKS];

    (void)type;
    (void)locale;
    iter->utext = NULL;
    iter->text = text;
    iter->length = mini_len(text, length);
    iter->index = 0;
    if (status) *status = U_ZERO_ERROR;
    return iter;
}

mini_UText *utext_openUChars( mini_UText *ut, const UChar *text,
                              int32_t length, UErrorCode *status )
{
    mini_UText *text_obj = ut;

    if (!text_obj)
        text_obj = &utexts[next_utext++ % MAX_UTEXTS];
    text_obj->text = text;
    text_obj->length = mini_len(text, length);
    if (status) *status = U_ZERO_ERROR;
    return text_obj;
}

void utext_close( mini_UText *ut )
{
    (void)ut;
}

int32_t ubrk_first( mini_UBreakIterator *iter )
{
    if (!iter) return UBRK_DONE;
    iter->index = 0;
    return iter->index;
}

int32_t ubrk_current( const mini_UBreakIterator *iter )
{
    if (!iter) return UBRK_DONE;
    return iter->index;
}

int32_t ubrk_next( mini_UBreakIterator *iter )
{
    const UChar *text;
    int32_t length;
    int32_t step;

    if (!iter) return UBRK_DONE;
    if (iter->utext)
    {
        text = iter->utext->text;
        length = iter->utext->length;
    }
    else
    {
        text = iter->text;
        length = iter->length;
    }
    if (!text || iter->index >= length) return UBRK_DONE;
    step = mini_step(text, iter->index, length);
    iter->index += step;
    if (iter->index > length) iter->index = length;
    return iter->index;
}

void ubrk_setUText( mini_UBreakIterator *iter, mini_UText *ut, UErrorCode *status )
{
    if (!iter) return;
    iter->utext = ut;
    iter->text = NULL;
    iter->length = 0;
    iter->index = 0;
    if (status) *status = U_ZERO_ERROR;
}

void ubrk_close( mini_UBreakIterator *iter )
{
    (void)iter;
}
