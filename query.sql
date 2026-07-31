SELECT Student.ime, Predmet.naziv
FROM Student, Ispit, Predmet
WHERE Student.indeks = Ispit.studentIndeks
AND Ispit.predmetId = Predmet.predmetId;
