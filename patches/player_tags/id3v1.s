@ Replaces the code that copies title, artist and album of an ID3v1 tag. Stock copies as much as fits, so a field without an end
@ mark runs on into the next one, keeps the spaces that fill a field, and takes a letter of a long comment for the track number.
@ player_patch.py defines READER, as in formats.s.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ TAG, READER + 0x33c	@ 128 bytes
	.equ COMMENT_END, 0x7d		@ zero if the comment is short enough for a track number behind it
	.equ TRACK, 0x7e
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ SIZES, 0x18
	.equ TEXT_SIZE, 30

	.text
	ldr	r4, =FIELDS
	ldr	r4, [r4]
	ldr	r1, =TAG + 3
	movs	r2, #0
1:	adds	r3, r4, r2
	ldrb	r3, [r3, #SIZES]
	cbz	r3, 4f
	ldr	r0, [r4, r2, lsl #2]
	subs	r3, #1
	cmp	r3, #TEXT_SIZE
	it	hi
	movhi	r3, #TEXT_SIZE
	mov	lr, #0
	strb	lr, [r0, r3]
2:	subs	r3, #1			@ from the end, to drop the spaces there
	blo	4f
	ldrb	ip, [r1, r3]
	cmp	ip, #' '
	bne	3f
	cmp	lr, #0
	it	eq
	moveq	ip, #0
3:	orr	lr, ip
	strb	ip, [r0, r3]
	b	2b
4:	adds	r1, #TEXT_SIZE
	adds	r2, #1
	cmp	r2, #3
	bne	1b
	ldr	r1, =TAG
	ldrb	r4, [r1, #TRACK]	@ player_patch.py makes the code behind this one store r4
	ldrb	r0, [r1, #COMMENT_END]
	cbnz	r0, 5f
	cbnz	r4, 6f
5:	movw	r4, #0xffff		@ no track number
6:	b	end
	.pool
	.org	0x9c
end:
