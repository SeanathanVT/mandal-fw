@ Shows a pairing code and asks whether the receiver shows the same, in bt.ap.
@ CODE is an unused word of btengine.ap. Its top bit marks a code from the module. Else it counts the turns that the
@ app still waits for the receiver after a yes.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ BASE, 0x180a15ec
	.equ NO, 0
	.equ YES, 1
	.equ CAN_ASK, 2
	.equ WAIT, 2200			@ turns of 10 ms, longer than the module's 21 s

	.section .p180a15ec, "ax"
	.balign	4
@ Replaces mov.w r8, #0 (the turns without a connection), in front of the connect request.
announce:
	push	{r3, lr}
	ldr	r1, code
	movs	r0, #0
	str	r0, [r1]
	mov	r8, r0
	movs	r0, #CAN_ASK
	bl	answer
	pop	{r3, pc}

@ Replaces the call of the pair request. r0: list entry
	.org	0x14
pair:
	push	{r0, lr}
	movs	r0, #CAN_ASK
	bl	answer
	pop.w	{r0, lr}
	b.w	announce + 0x180e11d4 - BASE

@ Sends r0 as message 0x331a, with the end of stock's sender of 0x331b.
answer:
	push	{r0, r1, r2, r3, r4, r5, r6, lr}
	strb.w	r0, [sp, #12]
	movw	r0, #0x331a
	b.w	announce + 0x180e125e - BASE

@ Replaces the call that handles keys, once per turn. Returns r0: the event, here one that the app ignores.
	.org	0x34
poll:
	ldr	r1, code
	ldr	r0, [r1]
	cmp	r0, #0
	blt	ask
	beq	1f
	subs	r0, #1
	str	r0, [r1]
	mov.w	r8, #0
1:	movs	r0, #0
	b.w	announce + 0x180a10ae - BASE

ask:
	push	{r4, r5, r6, r7, lr}
	sub	sp, #44			@ box (12 bytes), text (12), characters (20)
	movs	r4, #0
	str	r4, [r1]
	bic	r0, r0, #0x80000000
	adr	r1, text
	ldm	r1, {r2, r3, r5, r6, r7}
	add	r1, sp, #24
	str	r1, [sp, #12]
	stm	r1!, {r2, r3, r5, r6, r7}
	subs	r1, #4			@ the last digit
	movs	r2, #10
	movs	r5, #6
2:	udiv	r3, r0, r2
	mls	r6, r3, r2, r0
	adds	r6, #'0'
	strb	r6, [r1], #-1
	mov	r0, r3
	subs	r5, #1
	bne	2b
	ldr	r0, settings
	ldrb	r0, [r0, #12]		@ language, for the font
	strb.w	r0, [sp, #16]
	movs	r0, #20
	strh.w	r0, [sp, #18]
	ldr	r0, style
	add	r1, sp, #12
	strd	r0, r1, [sp]
	str	r4, [sp, #8]
	movs	r5, #5
@ The player closes a box after 4 seconds without a press. Asks 5 times, unless the connection has ended.
3:	movw	r0, #0x8002
	mov	r1, sp
	bl	announce + 0x18d61a3c - BASE
	mov	r6, r0
	movw	r1, #0x8014		@ closed, or the back button
	cmp	r0, r1
	bne	4f
	ldr	r1, closed
	ldrb	r1, [r1]
	cbz	r1, 4f
	ldr	r1, status
	ldrb	r1, [r1]
	subs	r1, #2			@ 2: failed, 3: connected
	cmp	r1, #1
	bls	4f
	subs	r5, #1
	bne	3b
4:	ldr	r4, code
	ldr	r0, [r4]
	cbnz	r0, 5f			@ a newer code, which this answer is not for
	movw	r1, #0x8306		@ the yes button
	cmp	r6, r1
	ite	eq
	moveq	r5, #YES
	movne	r5, #NO
	mov	r0, r5
	bl	answer
	cbz	r5, 5f
	movw	r0, #WAIT
	str	r0, [r4]
	movs	r1, #3
	movs	r0, #27			@ "waiting"
	bl	announce + 0x1806102c - BASE
5:	mov	r0, r6
	add	sp, #44
	pop	{r4, r5, r6, r7, pc}

	.balign	4
code:	.word	0x10e54c
settings: .word	0x2000f4
style:	.word	0xffff0300		@ yes and no buttons, no title
closed:	.word	0x20004b
status:	.word	0x20001b
text:	.asciz	"Bluetooth: 000000"
	.balign	4
