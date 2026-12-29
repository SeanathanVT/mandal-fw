@ Song tags, track numbers and the play position for the Bluetooth module, in mengine.ap.
@ Each section is named after the address it replaces.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ STATE, 0x20090c		@ 0 and 1 stopped, 2 playing, 3 seeking, 4 paused
	.equ ELAPSED, 0x04		@ milliseconds, from STATE
	.equ TOTAL_TIME, 0x14
	.equ START_ARGS, 0xfc
	.equ DECODER, 0x200804
	.equ SONG, 0x200938
	.equ FORMAT, 9
	.equ PATH, 0x38
	.equ EXTENSION, 0x3c
	.equ TASKS, 0x202f8c
	.equ BLUETOOTH_TASK, 0x24
	.equ LINK, 0x202fbc		@ bit 1 of byte 0x12: a receiver is connected
	.equ PACKETS, 0x304e00		@ shared with btengine.ap, which adds the packet headers
	.equ PACKETS_LEN, 0xdc
	.equ TEXT, 0x1a171abc		@ output of CONVERT
	@ The tag reader's fields, which end at 0x24. The patch keeps its variables in the unused bytes after them.
	.equ FIELDS, 0x200a64
	.equ GENRE, 0x0c
	.equ TRACK_TEXT, 0x14
	.equ GENRE_LEN, 0x1b
	.equ TRACK_TEXT_LEN, 0x1d
	.equ TRACK_NUMBER, 0x22		@ set when the tag holds a number (M4A, WMA, ID3v1), else 0 or 0xffff
	.equ BUFFERS, 0x200b1c		@ stock text buffers: title 92 bytes, artist and album 52, genre 20
	.equ BUFFERS_LEN, 216
	.equ GENRE_TEXT, 0x200be0
	.equ LAST, 0x24			@ elapsed time at the last check
	.equ TRACK, 0x28
	.equ TRACKS, 0x29
	.equ SENT, 0x2a			@ the receiver has the tags of this song

@ End of the check that runs four times a second. The stock code only sets the byte at LINK + 1.
	.section .p00110ba4, "ax"
	.balign	4
poll:
	b	tail
	ldr	r0, poll + 0x80		@ =LINK
	ldrb	r1, [r0, #2]
	cmp	r1, #1
	bne	1f
	ldrb	r1, [r0, #9]
	cmp	r1, #1
	beq	1f
	bl	poll + 0x110dc4 - 0x110ba4
	movs	r0, #0
	bl	poll + 0x110d92 - 0x110ba4
	ldr	r1, poll + 0x68		@ =pointer to STATE
	ldr	r1, [r1]
	movs	r0, #0
	strh	r0, [r1]
	strb	r0, [r1, #2]
	b	tail
update_far:
	movw	ip, #0x1605		@ update
	movt	ip, #0x1a17
	bx	ip
end:
	add	sp, #0x18
	pop	{r4, pc}
	.org	0x110bda - 0x110ba4
1:	bl	poll + 0x110dba - 0x110ba4
	nop				@ 0x110bde and the next one are also reached from the unchanged code
tail:
	ldr	r3, poll + 0x68		@ =pointer to STATE
	ldr	r3, [r3]
	ldrb	r0, [r3]
	ldr	r1, poll + 0x80		@ =LINK
	movs	r2, #1
	cmp	r0, #1
	it	ls
	movls	r2, #2
	strb	r2, [r1, #1]
	ldrb	r1, [r1, #0x12]
	lsls	r1, r1, #30
	bmi	2f
	strb	r1, [r3, #FIELDS + SENT - STATE]
	b	end
2:	cmp	r2, #1
	bne	end
	bl	update_far
	b	end

@ A song starts. r4: 0 from its beginning, 1 at a position, 2 and 3 fast in either direction.
@ Stock reads the tags only for 0. The file must be read before the decoder gets the position.
	.section .p1a0b1890, "ax"
	.balign	4
start:
	ldr	r5, =STATE
	movs	r0, #2
	cmp	r4, #1
	it	hi
	movhi	r0, #4
	strb	r0, [r5]
	bl	start + 0x1a171600 - 0x1a0b1890
	adds	r5, #START_ARGS
	cbz	r4, 3f
	movs	r2, #4
	cmp	r4, #2
	beq	2f
	bhi	1f
	mov	r2, r5
	movs	r1, #0x15
	bl	decoder
	b	3f
1:	ldr	r0, =0xffffec78
	movs	r1, #0
	strd	r0, r1, [r5]
	str	r1, [r5, #8]
	mov	r2, r5
	movs	r1, #0x15
	bl	decoder
	subs	r2, r4, #7
2:	movs	r1, #0x20
	bl	decoder
3:	b	start + 0x1a0b1908 - 0x1a0b1890
decoder:
	ldr	r0, =DECODER
	ldr	r0, [r0]
	b	start + 0x1a0b1cd0 - 0x1a0b1890
	.pool

	.section .p1a171600, "ax"
	.balign	4
	.equ LOCATE, sender + 0x446
	.equ OPEN, sender + 0x450
	.equ READ, sender + 0x45a
	.equ RESTORE, sender + 0x464
	.equ MEMORY, sender + 0x46e	@ r3: 0 copy, 1 fill
	.equ FORMAT_OF, sender + 0x220
	.equ CONVERT, sender + 0x2a0	@ to UTF-8
	.equ POST, sender + 0x1a551760 - 0x1a171600
sender:
	b.w	read_tags
update:					@ 0x1a171604, called from poll
	push	{r4, r5, r6, r7, lr}
	sub	sp, #12
check:
	ldr	r5, =FIELDS
	ldr	r6, =STATE
	ldr	r0, =TASKS
	ldrb	r1, [r0, #BLUETOOTH_TASK]
	cbz	r1, offline
	ldrb	r1, [r0, #LINK - TASKS + 0x12]
	lsls	r1, r1, #30
	bpl	offline
	ldrb	r0, [r5, #SENT]
	cbz	r0, send_tags
	ldr	r0, [r6, #ELAPSED]
	ldr	r1, [r5, #LAST]
	str	r0, [r5, #LAST]
	subs	r1, r0, r1
	cmp	r1, #2000		@ a seek moves the time further, or back
	bls	done
send_position:
	movw	r1, #0x332c
	bl	post
done:
	add	sp, #12
	pop	{r4, r5, r6, r7, pc}
offline:
	movs	r0, #0
	strb	r0, [r5, #SENT]
	b	done

send_tags:
	ldr	r7, =PACKETS
	mov	r0, r7
	movs	r1, #0
	movs	r2, #PACKETS_LEN
	movs	r3, #1
	bl	MEMORY
	adr	r4, texts
1:	ldrb	r0, [r4]
	ldr	r0, [r5, r0]
	ldrb	r1, [r4, #1]
	bl	CONVERT
	sxth	r0, r0
	adds	r0, #1			@ -1: not convertible
	beq	2f
	ldrb	r0, [r4, #2]
	add	r0, r7
	ldr	r1, =TEXT
	ldrb	r2, [r4, #3]
	movs	r3, #0
	bl	MEMORY
2:	ldrb	r0, [r4], #4
	cmp	r0, #4
	bne	1b
	@ The genre has 20 bytes: 17 of text, a zero, the track number and the number of tracks.
	add	r0, r7, #0x8d
	ldr	r1, =GENRE_TEXT
	movs	r2, #17
	movs	r3, #0
	bl	MEMORY
	ldrh	r0, [r5, #TRACK]
	strh	r0, [r7, #0x8d + 18]
	movs	r0, #1
	strb	r0, [r5, #SENT]
	ldr	r0, [r6, #TOTAL_TIME]
	movw	r1, #0x332b
	bl	post
	ldr	r0, [r6, #ELAPSED]
	str	r0, [r5, #LAST]
	b	send_position

@ Send message r1 with r0 in seconds to btengine.ap.
post:
	push	{r2, r3, r4, lr}
	str	r1, [sp]
	mov	r1, #1000
	udiv	r0, r0, r1
	rev16	r0, r0
	strh	r0, [sp, #4]
	mov	r1, sp
	movs	r0, #0x1d
	bl	POST
	pop	{r2, r3, r4, pc}

@ {field pointer, CONVERT's field number, place in the packets, size}
	.balign	4
texts:	.byte	0, 0, 0x05, 72		@ title
	.byte	8, 1, 0x53, 52		@ album
	.byte	4, 3, 0xa7, 52		@ artist

@ Runs at every song start, with or without a receiver: the file cannot be read again while it plays.
read_tags:
	push	{r4, r5, r6, r7, lr}
	sub	sp, #52
	ldr	r4, =SONG + PATH
	ldrb	r1, [r4, #FORMAT - PATH]
	mov	r0, r4
	bl	LOCATE
	mov	r0, sp
	movs	r1, #0
	movs	r2, #52
	movs	r3, #1
	bl	MEMORY
	ldr	r6, =BUFFERS
	mov	r0, r6
	movs	r1, #0
	movs	r2, #BUFFERS_LEN
	movs	r3, #1
	bl	MEMORY
	ldr	r5, =FIELDS
	add	r1, r6, #92		@ artist
	add	r2, r6, #144		@ album
	mov	r3, sp			@ the genre goes to the stack: its own buffer holds only 10 characters
	movs	r7, #0
	mov	r0, r5
	stmia	r0!, {r6}
	stmia	r0!, {r1, r2, r3, r7}
	adds	r6, #GENRE_TEXT - BUFFERS
	str	r6, [r0]		@ TRACK_TEXT
	ldr	r0, =92 | 52 << 8 | 52 << 16 | 40 << 24
	str	r0, [r5, #0x18]
	mov	r0, #18 << 8
	strh	r0, [r5, #TRACK_TEXT_LEN - 1]
	strh	r7, [r5, #TRACK_NUMBER]
	strb	r7, [r5, #SENT]
	adds	r0, r4, #EXTENSION - PATH
	bl	FORMAT_OF
	mov	r6, r0
	mov	r0, r4
	bl	OPEN
	cbz	r0, 1f
	mov	r2, r6
	movs	r1, #0
	mov	r0, r5
	bl	READ
	ldrb	r1, [r4, #FORMAT - PATH]
	mov	r0, r4
	bl	RESTORE
1:	ldrh	r0, [r5, #TRACK_NUMBER]
	subs	r1, r0, #1
	movw	r2, #0xfffe
	cmp	r1, r2
	blo	3f
	ldr	r1, =GENRE_TEXT		@ "3" or "3/12", in one-byte text or UTF-16 with a byte-order mark
	movs	r2, #1
	ldrh	r0, [r1]
	movw	r3, #0xfeff
	cmp	r0, r3
	itt	eq
	addeq	r1, #2
	moveq	r2, #2
	bl	number
	mov	r6, r0
	adds	r3, #'0' - '/'
	bne	2f
	add	r1, r2
	bl	number
	mov	r7, r0
2:	mov	r0, r6
3:	@ shortcut: each number has one byte, use a packet of its own if songs above 255 matter
	cmp	r0, #255
	it	hi
	movhi	r0, #0
	cmp	r7, #255
	it	hi
	movhi	r7, #0
	strb	r0, [r5, #TRACK]
	strb	r7, [r5, #TRACKS]
	mov	r0, sp
	movs	r1, #1			@ converts up to 52 bytes
	bl	CONVERT
	ldr	r0, =GENRE_TEXT
	ldr	r1, =TEXT
	movs	r2, #20
	movs	r3, #0
	bl	MEMORY
	add	sp, #40			@ update's frame
	b	check

@ r1: digits, r2: bytes per character. Returns the value, with r1 at the next character and r3 its distance from '0'.
number:
	movs	r0, #0
1:	ldrb	r3, [r1]
	subs	r3, #'0'
	cmp	r3, #9
	bhi	2f
	add	r0, r0, r0, lsl #2
	add	r0, r3, r0, lsl #1
	add	r1, r2
	b	1b
2:	bx	lr
	.pool
