SELECT ime
FROM Student, Ispit
WHERE Student.indeks = Ispit.studentIndeks
AND predmetId = 13
AND ocena = 10;