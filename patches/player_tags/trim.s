@ Tag reader, in all four apps: drop the spaces before a UTF-16 text, but not its byte-order mark, which stock drops too.
@ Replaces the loop of the function that drops spaces at both ends. r4: the text, r5: the next letter, r7: start of the result,
@ r8: end of the last word, r9: 0 up to the first letter, r11: 0 after a space
	.syntax unified
	.cpu cortex-m3
	.thumb
1:	ldrh	r0, [r5], #2
	cmp	r0, #' '
	bne	2f
	mov	r11, #0
	cmp	r9, #0
	bne	3f
	ldrh	r0, [r4]		@ the mark, in place of the last space
	subs	r7, r5, #2
	strh	r0, [r7]
	b	3f
2:	mov	r9, r0
	mov	r11, r0
	mov	r8, r5
3:	ldrh	r0, [r5]		@ unchanged
	cmp	r0, #0			@ unchanged
	bne	1b
