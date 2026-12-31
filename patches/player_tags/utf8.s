@ Tag reader, in all four apps: UTF-8 to UTF-16. Stock knows no letters of four bytes, such as emoji, and repeats the letter before them instead.
@ Replaces the stock function. r0: the text, r1: destination, r2: gets the size of the result with its end
	.syntax unified
	.cpu cortex-m3
	.thumb
	push	{r4, r5, r6, r7, lr}
	mov	r7, r1
1:	ldrb	r3, [r0], #1
	cbz	r3, 5f
	mvn	r5, r3
	lsls	r5, #24
	clz	r5, r5			@ bytes of the letter, or 0 for ASCII
	subs	r5, #2
	cmp	r5, #2
	bhi	4f
	movs	r6, #0x1f
	lsrs	r6, r5
	ands	r6, r3
	mov	r4, r0
2:	ldrb	ip, [r4], #1
	cmp	ip, #0
	beq	5f			@ a cut letter
	eor	ip, #0x80
	cmp	ip, #0x3f
	bhi	4f			@ not UTF-8: take the byte for a letter of Latin-1
	orr	r6, ip, r6, lsl #6
	subs	r5, #1
	bpl	2b
	mov	r0, r4
	mov	r3, r6
	subs	r6, #0x10000
	blo	4f
	lsrs	r6, #10
	orr	r6, #0xd800
	strh	r6, [r1], #2
	bfc	r3, #10, #22
	orr	r3, #0xdc00
4:	strh	r3, [r1], #2
	b	1b
5:	movs	r3, #0
	strh	r3, [r1], #2
	subs	r1, r7
	strh	r1, [r2]
	pop	{r4, r5, r6, r7, pc}
