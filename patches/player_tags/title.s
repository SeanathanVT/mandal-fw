@ Tag reader, in all four apps: keep the title tag and use the file name only when it is empty.
@ Replaces 14 bytes that always put the file name in the title buffer. r4 points to the reader's fields.
	.syntax unified
	.cpu cortex-m3
	.thumb
	ldr	r3, [r4]
	ldrb	r3, [r3]
	cbnz	r3, . + 0x1a		@ past the call and the 8.3 name clean-up
	ldrb	r2, [r4, #0x18]		@ buffer size in bytes, halved for the count of characters
	lsrs	r2, r2, #1
	movs	r0, #2			@ file system function 2: get the file name
	str	r0, [sp]
