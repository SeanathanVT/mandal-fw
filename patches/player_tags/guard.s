@ Ends a tag parser that would never return: stock ones loop on some damaged or incomplete files.
@ One source for the four copies of the reader, at the end of the reader's bank. Texts found so far are kept.
@ player_patch.py defines READER and SHIFT, as in formats.s.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, READER + 0x598
	.equ MOUNT, start + SHIFT + 0x29c - 0x598	@ these two hold pointers to the file system's handles
	.equ FILE, start + SHIFT + 0x2a0 - 0x598
	.equ READ, start + SHIFT + 0x11a - 0x598
	.if SHIFT			@ playlist.ap has its two system call stubs the other way round
	.equ SYSTEM, start + 0x300 - 0x598
	.else
	.equ SYSTEM, start + 0x30a - 0x598
	.endif
	.equ POSITION, READER + 0x588
	.equ GET_SIZE, 9
	.equ MAX_READS, 0x4000		@ of 64 bytes at most, for a loop that stays inside the file

	.text
@ Call the parser at r2 with the arguments r0 and r1. Returns its result, or 0 if it was ended.
start:
	mov	ip, sp
	adr	r3, state
	stmia	r3!, {r4, r5, r6, r7, ip, lr}
	push	{r0, r1, r2, lr}
	mov	r0, #MAX_READS
	str	r0, [r3, #4]
	mov	r0, #-1			@ no limit if the size is not known
	str	r0, [r3]
	mov	r1, r3
	ldr	r2, FILE
	ldr	r2, [r2]
	ldr	r0, MOUNT
	ldr	r0, [r0]
	movs	r3, #GET_SIZE
	push	{r3, r4}
	movs	r3, #0
	bl	SYSTEM
	add	sp, #8
	pop	{r0, r1, r2, lr}
	bx	r2

@ Replaces the start of READ.
	.org	0x40
guard:
	adr	r3, state
	ldr	ip, [r3, #24]
	ldr	r2, =POSITION
	ldr	r2, [r2]
	cmp	r2, ip
	bhs	1f
	ldr	r2, [r3, #28]
	subs	r2, #1
	str	r2, [r3, #28]
	beq	1f
	push	{r3, r4, r5, r6, r7, r8, r9, lr}
	b.w	READ + 4
1:	ldmia	r3, {r4, r5, r6, r7, ip, lr}
	mov	sp, ip
	movs	r0, #0
	bx	lr

	.pool
	.balign	4
state:	.space	32			@ r4 to r7, sp, lr, size of the file, reads left
