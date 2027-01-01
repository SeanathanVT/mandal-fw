@ Song tags, track numbers and the play position for the Bluetooth module, in mengine.ap.
@ Each section is named after the address it replaces.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ STATE, 0x20090c		@ 0 stopped, 1 paused, 2 playing, 3 seeking, 4 fast in either direction
	.equ ELAPSED, 0x04		@ milliseconds, from STATE
	.equ TOTAL_TIME, 0x14
	.equ SHUFFLE, 0x2f		@ 0 or 0x10
	.equ REPEAT, 0x30		@ 0 off, 1 one song, 2 all, 3 the start of each song, in a folder also 4 all and 5 off
	.equ START_ARGS, 0xfc
	.equ DECODER, 0x200804
	.equ SONG, 0x200938
	.equ FORMAT, 9
	.equ PATH, 0x38
	.equ EXTENSION, 0x3c
	.equ TASKS, 0x202f8c
	.equ BLUETOOTH_TASK, 0x24
	.equ LINK, 0x202fbc		@ bit 1 of byte 0x12: a receiver is connected
	.equ CHARGER, 0x0d		@ from LINK, kept by the open app: 0 not charging, 1 charging, 2 full
	.equ LEVEL, 0x0e		@ of the battery, 0 to 5
	.equ IN_FOLDER, 0x17		@ set by the file browser
	.equ APP_SETTINGS, 0x202f88	@ pointer to the open app's copy of the stored settings
	.equ MUSIC_SETTINGS, 0x200488	@ where music.ap and setting.ap keep it, repeat at 0x2d and shuffle at 0x2e
	.equ PACKETS, 0x304e00		@ shared with btengine.ap, which adds the packet headers
	.equ PACKETS_LEN, 0xfc
	.equ REQUEST, 0x10e527		@ in btengine.ap, zero at its start: a receiver's choice as 0x80 | shuffle | repeat
	.equ RAW, 0x1a171abc		@ this bank's own buffers: the file's title, artist, album and genre
	.equ RAW_LEN, 460
	@ The tag reader's fields, which end at 0x24. The patch keeps its variables in the unused bytes after them.
	.equ FIELDS, 0x200a64
	.equ TRACK_TEXT_LEN, 0x1d
	.equ TRACK_NUMBER, 0x22		@ set when the tag holds a number (M4A, WMA, ID3v1), else 0 or 0xffff
	.equ BUFFERS, 0x200b1c		@ the same as UTF-8: title 72 bytes, artist and album 52, genre 40
	.equ BUFFERS_LEN, 216
	.equ LAST, 0x24			@ elapsed time at the last check
	.equ TRACK, 0x28
	.equ TRACKS, 0x29
	.equ SENT, 0x2a			@ 0 until the receiver has the tags of this song, then the settings it has
	.equ CHOSEN, 0x2b		@ 1 after a receiver's choice, for settings.s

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
2:	cmp	r0, #0
	beq	end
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
	it	lo
	strlo	r4, [r5, #ELAPSED]	@ 0, not the last song's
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
	.equ CONVERT, sender + 0x2a0
	.equ SETTINGS, sender + 0x340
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
	bl	SETTINGS
	str	r0, [sp]
	ldrb	r1, [r5, #SENT]
	cbz	r1, send_tags
	cmp	r0, r1
	bne	send_settings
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
	add	r0, r7
	ldrb	r1, [r4, #1]
	ldr	r2, =BUFFERS
	add	r1, r2
	ldrb	r2, [r4, #2]
	movs	r3, #0
	bl	MEMORY
	ldrb	r0, [r4], #4
	cmp	r0, #0x8d
	bne	1b
	@ The genre has 52 bytes: 40 of text, zeros, the track number and the number of tracks.
	ldrh	r0, [r5, #TRACK]
	strh	r0, [r7, #0x8d + 50]
	ldr	r0, [r6, #TOTAL_TIME]
	movw	r1, #0x332b
	bl	post
send_settings:				@ as a position that no song reaches
	ldr	r0, [sp]
	strb	r0, [r5, #SENT]
	orr	r0, #0xff00
	movw	r1, #0x332c
	bl	post_number
	ldr	r0, [r6, #ELAPSED]
	str	r0, [r5, #LAST]
	b	send_position

@ Send message r1 with r0 in seconds to btengine.ap.
post:
	mov	r2, #1000
	udiv	r0, r0, r2
post_number:
	push	{r2, r3, r4, lr}
	str	r1, [sp]
	rev16	r0, r0
	strh	r0, [sp, #4]
	mov	r1, sp
	movs	r0, #0x1d
	bl	POST
	pop	{r2, r3, r4, pc}

@ {place in the packets, place in BUFFERS, size}
	.balign	4
texts:	.byte	0x05, 0, 72, 0		@ title
	.byte	0xc7, 72, 52, 0		@ artist
	.byte	0x53, 124, 52, 0	@ album
	.byte	0x8d, 176, 40, 0	@ genre

@ Runs at every song start, with or without a receiver: the file cannot be read again while it plays.
read_tags:
	push	{r4, r5, r6, r7, lr}
	sub	sp, #20
	ldr	r4, =SONG + PATH
	ldrb	r1, [r4, #FORMAT - PATH]
	mov	r0, r4
	bl	LOCATE
	ldr	r6, =RAW
	mov	r0, r6
	movs	r1, #0
	mov	r2, #RAW_LEN
	movs	r3, #1
	bl	MEMORY
	ldr	r5, =FIELDS
	add	r1, r6, #148		@ artist
	add	r2, r6, #256		@ album
	add	r3, r6, #364		@ genre
	movs	r7, #0
	str	r7, [sp]
	mov	r0, r5
	stmia	r0!, {r6}
	stmia	r0!, {r1, r2, r3, r7}
	mov	r1, sp
	str	r1, [r0]		@ track number
	ldr	r0, =148 | 108 << 8 | 108 << 16 | 96 << 24
	str	r0, [r5, #0x18]
	mov	r0, #18 << 8
	strh	r0, [r5, #TRACK_TEXT_LEN - 1]
	strh	r7, [r5, #TRACK_NUMBER]
	strb	r7, [r5, #SENT]
	strb	r7, [r5, #TRACKS]	@ total.s sets it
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
	ldrh	r7, [sp, #1]		@ the M4A parser leaves the number of tracks here
	rev16	r7, r7
	subs	r1, r0, #1
	movw	r2, #0xfffe
	cmp	r1, r2
	blo	3f
	movs	r7, #0
	mov	r1, sp			@ "3" or "3/12", in one-byte text or UTF-16 with a byte-order mark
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
	cbz	r7, 5f
	strb	r7, [r5, #TRACKS]
5:
	ldr	r4, =BUFFERS
	mov	r0, r4
	movs	r1, #0
	movs	r2, #BUFFERS_LEN
	movs	r3, #1
	bl	MEMORY
	adr	r7, sizes
	ldr	r6, =RAW
4:	mov	r0, r6
	mov	r1, r4
	ldrb	r2, [r7, #1]
	bl	CONVERT
	ldrb	r0, [r7], #2
	add	r6, r0
	ldrb	r0, [r7, #-1]
	add	r4, r0
	cmp	r0, #40
	bne	4b
	add	sp, #8			@ update's frame
	b	check

@ {bytes in RAW, bytes in BUFFERS}
	.balign	4
sizes:	.byte	148, 72, 108, 52, 108, 52, 96, 40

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

@ Text r0 from the tag reader to UTF-8 at r1, at most r2 bytes and only whole characters.
	.section .p1a1718a0, "ax"
	.balign	4
	.equ MEMORY_2, convert + 0x1a171a6e - 0x1a1718a0
	.equ CODE_PAGE, convert + 0x1a171a78 - 0x1a1718a0
convert:
	push	{r4, r5, r6, lr}
	sub	sp, #148
	mov	r4, r0
	mov	r5, r1
	mov	r6, r2
	ldrh	r0, [r4]
	movw	r1, #0xfeff
	cmp	r0, r1
	beq	2f
	movw	r1, #0xbbef
	cmp	r0, r1
	bne	1f
	ldrb	r0, [r4, #2]
	cmp	r0, #0xbf
	beq	utf8
1:	mov	r0, sp			@ one-byte text in the code page of the menu language
	movs	r1, #0
	movs	r2, #148
	movs	r3, #1
	bl	MEMORY_2
	mov	r0, sp
	mov	r1, r4
	mov	r2, r6
	movs	r3, #0x1b
	bl	CODE_PAGE
	sub	r4, sp, #2
2:	ldrh	r0, [r4, #2]!
	cbz	r0, 9f
	cmp	r0, #0x80
	blo	one
	cmp	r0, #0x800
	blo	two
	subs	r6, #3
	bmi	9f
	lsrs	r1, r0, #12
	orr	r1, #0xe0
	strb	r1, [r5], #1
	ubfx	r1, r0, #6, #6
	orr	r1, #0x80
	b	last
two:	subs	r6, #2
	bmi	9f
	lsrs	r1, r0, #6
	orr	r1, #0xc0
last:	strb	r1, [r5], #1
	and	r0, #0x3f
	orr	r0, #0x80
	strb	r0, [r5], #1
	b	2b
one:	subs	r6, #1
	bmi	9f
	strb	r0, [r5], #1
	b	2b
utf8:	adds	r4, #3			@ the module drops a character that is cut here
1:	ldrb	r0, [r4], #1
	cbz	r0, 9f
	strb	r0, [r5], #1
	subs	r6, #1
	bne	1b
9:	add	sp, #148
	pop	{r4, r5, r6, pc}

@ r5: FIELDS, r6: STATE. Takes over a receiver's choice, which the engine uses for the next song like one from its
@ own menu. Returns 0x80 | paused << 5 | shuffle | repeat, and in the bits 2, 3 and 6 the battery as AVRCP counts it:
@ 0 normal, 1 warning, 2 critical, 3 external power, 4 full.
	.org	0x340 - 0x2a0
settings:
	ldr	r1, =REQUEST
	ldrb	r0, [r1]
	bic	r2, r0, #0x13
	cmp	r2, #0x80
	bne	report
	and	r2, r0, #3
	cmp	r2, #3
	beq	report
	movs	r3, #0
	strb	r3, [r1]
	ldr	r1, =LINK
	ldrb	r3, [r1, #IN_FOLDER]
	ldrb	ip, [r6, #REPEAT]
	cmp	ip, #4
	it	lo
	cmplo	r3, #1
	blo	1f
	cmp	r2, #1
	itt	ne
	lsrne	r2, r2, #1
	rsbne	r2, r2, #5
1:	and	r0, #0x10
	strb	r0, [r6, #SHUFFLE]
	strb	r2, [r6, #REPEAT]
	movs	r3, #1
	strb	r3, [r5, #CHOSEN]
	ldr	r1, [r1, #APP_SETTINGS - LINK]
	ldr	r3, =MUSIC_SETTINGS
	cmp	r1, r3
	bne	report
	ldrh	r1, [r3]		@ 0x55aa in a block that is loaded
	movw	ip, #0x55aa
	cmp	r1, ip
	bne	report
	strb	r2, [r3, #0x2d]
	strb	r0, [r3, #0x2e]
	ldr	r1, =0x110274		@ code of the open app, here from music.ap
	ldr	r1, [r1]
	ldr	r2, =0xf2404604
	cmp	r1, r2
	bne	report
	mov	r1, #0x200000		@ its variables
	movs	r0, #0
	strb	r0, [r1, #0xa]		@ "shuffle all" was chosen from a list
	ldrb	r0, [r1, #0x1d]
	orr	r0, #2			@ draw the repeat icon
	strb	r0, [r1, #0x1d]
	movs	r0, #1
	strb	r0, [r1, #3]
report:
	ldrb	r1, [r6, #REPEAT]
	lsls	r1, r1, #1
	movw	r0, #2 << 8 | 2 << 4 | 1 << 2	@ two bits for each repeat mode
	lsrs	r0, r1
	and	r0, #3
	ldrb	r1, [r6, #SHUFFLE]
	orrs	r0, r1
	ldrb	r1, [r6]
	cmp	r1, #1			@ paused
	it	eq
	orreq	r0, #0x20
	ldr	r2, =LINK
	ldrb	r1, [r2, #CHARGER]
	cbz	r1, 3f
	adds	r1, #2
	b	4f
3:	ldrb	r1, [r2, #LEVEL]
	rsbs	r1, r1, #2
	it	mi
	movmi	r1, #0
4:	and	r2, r1, #3
	orr	r0, r0, r2, lsl #2
	and	r1, #4
	orr	r0, r0, r1, lsl #4
	orr	r0, #0x80
	bx	lr
	.pool

@ The tag reader's helper that copies r4 bytes from the file to r7. Stock stops after 64, the size of the reader's own
@ buffers (0x1d......). The text buffers here (0x1a......) are larger, and the caller checks their size.
	.section .p1d091f26, "ax"
	adds	r5, r0, r4
	mov	r6, r4
	lsls	r0, r7, #5
	bpl	1f
	cmp	r6, #64
	bls	1f
	movs	r6, #64
1:	lsrs	r5, r5, #9
	bne	. + 0x1d091f4c - 0x1d091f36
