@ The tag reader's helper, in all four apps, that copies r4 bytes from the file to r7. Stock stops after 64, the size of the reader's
@ own buffers (0x1c...... or 0x1d......). The fields have other addresses and can be larger, and the caller checks their size.
	.syntax unified
	.cpu cortex-m3
	.thumb
	adds	r5, r0, r4
	mov	r6, r4
	lsls	r0, r7, #5
	bpl	1f
	cmp	r6, #64
	bls	1f
	movs	r6, #64
1:	lsrs	r5, r5, #9
	bne	. + 0x16
