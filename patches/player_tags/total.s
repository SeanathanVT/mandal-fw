@ Reads the number of tracks from a FLAC or Ogg comment of its own, for the Bluetooth sender in mengine.ap only.
@ It follows the FLAC parser in that parser's bank. ogg.s calls it too.
@ player_patch.py defines READER, as in formats.s.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ FIND_NAME, total - 0x354	@ r0: LINE. Returns the number of the field, or -1
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ TRACKS, 0x29		@ from the reader's fields, as in mengine.s
	.equ LINE_SIZE, 64
	.equ END, '=' & ~0x20

	.text
@ r0: the comment, r1: its size. Keeps r0.
total:
	push	{r4, r5, r6, lr}
	cmp	r1, #LINE_SIZE
	it	hi
	movhi	r1, #LINE_SIZE
	adr	r4, names
	bl	compare
	adr	r4, names + 11
	bl	compare
	pop	{r4, r5, r6, pc}

@ r4: a name
compare:
	mov	r2, r0
	mov	r3, r1
1:	subs	r3, #1
	blo	4f
	ldrb	r5, [r2], #1
	ldrb	r6, [r4], #1
	bic	r5, #0x20		@ a small letter
	cmp	r5, r6
	bne	4f
	cmp	r6, #END
	bne	1b
	movs	r5, #0
2:	subs	r3, #1
	blo	3f
	ldrb	r6, [r2], #1
	subs	r6, #'0'
	cmp	r6, #9
	bhi	3f
	add	r5, r5, r5, lsl #2
	add	r5, r6, r5, lsl #1
	cmp	r5, #255		@ all that the packet has room for
	bls	2b
	movs	r5, #0
3:	ldr	r2, =FIELDS
	ldr	r2, [r2]
	strb	r5, [r2, #TRACKS]
4:	bx	lr

@ Replaces the call of FIND_NAME in the FLAC parser, which has the size of the comment at [sp, #4].
	.org	0x5c
flac:
	ldr	r1, [sp, #4]
	push	{r3, lr}
	bl	total
	pop	{r3, lr}
	b.w	FIND_NAME
	.pool
names:	.ascii	"TRACKTOTAL", "\035"
	.ascii	"TOTALTRACKS", "\035"
