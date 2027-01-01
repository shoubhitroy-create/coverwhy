package com.example.shop;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.Test;

class InvoiceTest {
    @Test
    void gross() {
        assertEquals(120, new Invoice(100).gross(20));
    }

    @Test
    void capped() {
        assertEquals(7, new Invoice(7).capped(50));
        assertEquals("small", new Invoice(7).size());
    }

    @Test
    @Disabled("fixture: a genuinely skipped test")
    void later() {
    }
}
